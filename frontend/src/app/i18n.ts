import { SHARED_LABELS_EN, SHARED_LABELS_FR } from "../lib/i18n-shared";
import type {
  ConversationState,
  DerivedProfile,
  Dossier,
  DossierField,
} from "../lib/dossier";

export type Lang = "fr" | "en";
export type Nationality = "unknown" | "other" | "algerian" | "tunisian" | "moroccan" | "eu_eea";
export type PermitType =
  | "student"
  | "employee"
  | "pluriannual"
  | "resident"
  | "visitor"
  | "private_family"
  | "receipt"
  | "other";
export type MissingContext = "nationality" | "permit_type" | "stage" | "city";

/** Selector order for the context panel. */
export const NATIONALITY_ORDER: Nationality[] = [
  "unknown",
  "algerian",
  "tunisian",
  "moroccan",
  "eu_eea",
  "other",
];

/**
 * Order for the inline missing-context chips. "unknown" is excluded: it answers nothing and
 * would re-run the same underspecified query. "other" is kept (it rules out the bilateral
 * agreement regimes, which changes the governing source).
 */
export const INLINE_NATIONALITY_ORDER: Nationality[] = [
  "algerian",
  "tunisian",
  "moroccan",
  "eu_eea",
  "other",
];

/** Permit types offered as inline chips ("other" carries no refinement). */
export const INLINE_PERMIT_TYPES: PermitType[] = [
  "student",
  "employee",
  "pluriannual",
  "resident",
  "visitor",
  "private_family",
  "receipt",
];

/** Journey stages offered as inline chips when stage is decisive and missing. */
export const INLINE_STAGES: JourneyStage[] = [
  "arriving",
  "renewing",
  "working",
  "finishing",
  "job_offer",
  "settling",
];

/** ISO-3166 alpha-2 code sent as `nationality_code` for bilateral-agreement regimes. */
export const NATIONALITY_ISO: Partial<Record<Nationality, string>> = {
  algerian: "DZ",
  tunisian: "TN",
  moroccan: "MA",
};

/** Translate a UI Nationality option into strict `ui_edits` without non-ISO sentinels. */
export function nationalityUiEdits(nat: Nationality): Record<string, unknown> {
  if (nat === "unknown") {
    return { nationality_iso: null, regime_override: null };
  }
  if (nat === "eu_eea") {
    return { nationality_iso: null, regime_override: "eu_eea_swiss" };
  }
  if (nat === "other") {
    return { nationality_iso: null, regime_override: "general" };
  }
  return { nationality_iso: NATIONALITY_ISO[nat] ?? null, regime_override: null };
}

/** Nationalities governed (wholly or partly) by a bilateral agreement. */
export function isTreatyNationality(nat: Nationality): boolean {
  return nat === "algerian" || nat === "tunisian" || nat === "moroccan";
}
export type ModelId =
  | "mistral-5-flash"
  | "deepseek"
  | "mistral-large-4-0"
  | "zai-glm-5-3"
  | "deepseek-v4-1-flash-1017";
/** Selector order for the model switcher. */
export const MODEL_IDS = [
  "mistral-5-flash",
  "deepseek",
  "mistral-large-4-0",
  "zai-glm-5-3",
  "deepseek-v4-1-flash-1017",
] as const;
export type JourneyStage =
  | "arriving"
  | "renewing"
  | "working"
  | "finishing"
  | "job_offer"
  | "settling";

export interface AnswerSentence {
  text: string;
  sources: number[];
  role?: "claim" | "gap" | "clarify";
}

export interface LegalBriefRegime {
  id: string;
  label: string;
  exclusivity: "general" | "complete" | "partial" | "eu_free_movement";
}

export interface LegalBriefFact {
  label: string;
  value: string;
  status: "meets" | "fails" | "not_applicable" | "info";
  source?: number | null;
}

export interface LegalBriefPortal {
  label: string;
  url: string;
}

export interface LegalBrief {
  governing_regime: LegalBriefRegime;
  verified_facts: LegalBriefFact[];
  official_portals: LegalBriefPortal[];
}

export interface AnswerBlock {
  heading: string | null;
  style: "prose" | "list";
  items: AnswerSentence[];
}

export interface SourceItem {
  n: number;
  ref: string;
  title: string;
  url: string;
  source_type: string;
  authority: string;
  in_force_on: string;
  in_force_from: string | null;
  checked_at: string | null;
  rule: string | null;
}

export interface CommuneOption {
  code: string;
  name: string;
  department: string;
  postal_codes: string[];
  region_code?: string | null;
}

export interface OfficeFallback {
  name: string;
  service_public_url: string;
}

export interface LocalOffice {
  commune_code: string;
  commune_name: string;
  department: string;
  office_id: string;
  office_name: string;
  office_type: "prefecture" | "sous_prefecture" | "prefecture_police";
  address: string | null;
  opening_hours: string[];
  opening_hours_note: string | null;
  phone: string | null;
  website_url: string | null;
  appointment_url: string | null;
  contact_form_url: string | null;
  service_public_url: string;
  source_updated_at: string | null;
  fetched_at: string;
  fallback_prefecture: OfficeFallback | null;
}

export type ToolCard = Record<string, unknown> & { tool?: string };

export interface ResourceLink {
  label: string;
  url: string;
}

export interface AskResponse {
  kind: "answer" | "refuse" | "handoff" | "abstain";
  lang: Lang;
  lang_detected?: boolean;
  model?: string | null;
  summary?: string | null;
  sentences: AnswerSentence[];
  blocks?: AnswerBlock[];
  follow_ups?: string[];
  missing_context?: MissingContext[];
  next_question?: string | null;
  local_office?: LocalOffice | null;
  tool_cards?: ToolCard[];
  sources: SourceItem[];
  links?: ResourceLink[];
  notices: string[];
  governing: "agreement" | "general" | null;
  regime_id?: string | null;
  brief?: LegalBrief | null;
  reason: string | null;
  abstain_reason: string | null;
  /** Daily question quota, present when the backend tracks it (anonymous or account). */
  quota?: { limit: number; used: number; remaining: number } | null;
  /** The `query_logs` row id for this answer, so the UI can attach feedback (POST /feedback). */
  query_log_id?: number | null;
  /** The HMAC token for `query_log_id` that POST /feedback requires with the vote
   *  (backend `app.feedback`); absent on older backends — turns without it cannot vote. */
  feedback_token?: string | null;
  /** The merged persistent dossier after this turn (backend `rag.dossier.Dossier.to_mapping`);
   *  the client sends it back as `AskRequest.dossier` on the next `/ask` call so known
   *  facts survive across turns. Absent on older backends. Legacy projection of `state`;
   *  multi-turn clients use `state` instead. */
  dossier?: Dossier | null;
  /** The authoritative multi-turn conversation state after this turn (backend
   *  `rag.turn_state.ConversationState` JSON); the client sends it back as
   *  `AskRequest.state` on the next `/ask` call. Absent on older backends. */
  state?: ConversationState | null;
  /** Server-computed derived profile after this turn (backend `DerivedProfile`:
   *  nationality label, regime ids, geo codes) — display only, never sent back.
   *  Absent on older backends. */
  derived?: DerivedProfile | null;
}

export interface StarterExample {
  category: string;
  short: string;
  icon: "briefcase" | "family" | "scale" | "treaty" | "graduation" | "residence";
  question: string;
  nationality?: Nationality;
  stage?: JourneyStage;
  permitType?: PermitType;
}

export interface SidebarSections {
  history: string;
  historyCount: (count: number) => string;
}

export interface Copy {
  heroTitle: string;
  heroCaption: string;
  tagline: string;
  newThread: string;
  sessionThreads: string;
  sessionPrivacyHint: string;
  emptyThreads: string;
  sections: SidebarSections;
  contextHeading: string;
  dossierHeading: string;
  dossierReset: string;
  dossierFields: Record<DossierField, string>;
  /** Localized labels for raw dossier enum values, per field (fallback: the raw value). */
  dossierValueLabels: {
    nationality: Record<string, string>;
    regime_id: Record<string, string>;
    permit: Record<string, string>;
    journey_stage: Record<string, string>;
  };
  deleteThread: string;
  questionPlaceholder: string;
  followUpPlaceholder: string;
  contextTriggerLabel: string;
  nationalityLabel: string;
  nationalityHint: string;
  nationalityOptions: Record<Nationality, string>;
  nationalityShort: Record<Nationality, string>;
  langFallbackNotice: string;
  stageLabel: string;
  stageAny: string;
  stages: Record<JourneyStage, string>;
  cityLabel: string;
  cityPlaceholder: string;
  cityHint: string;
  cityClear: string;
  cityNoResults: string;
  citySearching: string;
  localOfficeHeading: string;
  officeTypes: Record<LocalOffice["office_type"], string>;
  officeAppointment: string;
  officeWebsite: string;
  officeServicePublic: string;
  officeFallbackLabel: string;
  officeAttribution: string;
  showOfficeDetails: string;
  hideOfficeDetails: string;
  nextStepPickCity: string;
  missingContextHeading: string;
  missingContextPrompts: {
    nationality: string;
    permit_type: string;
    stage: string;
    city: string;
    multi: string;
  };
  permitTypeLabel: string;
  permitTypeAny: string;
  permitTypeOptions: Record<PermitType, string>;
  modelLabel: string;
  modelHint: string;
  modelOptions: Record<ModelId, string>;
  modelShortOptions: Record<ModelId, string>;
  modelRegions: Record<ModelId, "EU" | "CN">;
  modelDescriptions: Record<ModelId, string>;
  modelWhy: string;
  modelWhyTitle: string;
  modelWhyLabel: string;
  askButton: string;
  askingButton: string;
  loadingSteps: string[];
  loadingTips: string[];
  loadingSlowNote: string;
  apiWakingNotice: string;
  apiReadyNotice: string;
  briefFactCount: (n: number) => string;
  examplesLabel: string;
  examples: StarterExample[];
  kindLabels: Record<AskResponse["kind"], string>;
  governingAgreement: string;
  governingAgreements: Record<string, string>;
  regimeShortLabels: Record<string, string>;
  sourcesHeading: string;
  answerHeading: string;
  relatedHeading: string;
  showAllSources: (count: number) => string;
  hideSources: string;
  copyAnswer: string;
  copied: string;
  exportPdf: string;
  exportPdfBusy: string;
  briefHeading: string;
  briefStatusLabels: Record<LegalBriefFact["status"], string>;
  summaryHeading: string;
  legalBasisHeading: string;
  legalBasisCount: (n: number) => string;
  collapseLabel: string;
  expandLabel: string;
  showLegalBasis: (n: number) => string;
  hideLegalBasis: string;
  gapLabel: string;
  clarifyLabel: string;
  clarifyReplyPlaceholder: string;
  clarifySend: string;
  clarifyPrefix: string;
  clarifyMultiHint: string;
  clarifySubmitSelected: (count: number) => string;
  streamStages: Record<"routing" | "extracting" | "retrieving" | "drafting" | "verifying", string>;
  feedbackUp: string;
  feedbackDown: string;
  verifiedRuleBadge: string;
  inForceOn: string;
  checkedAt: string;
  sourceTypes: Record<string, string>;
  secondaryBadge: string;
  noticesHeading: string;
  noticesCompactHint: string;
  handoffLinksHeading: string;
  fallbackFollowUps: Record<JourneyStage | "default", string[]>;
  errors: {
    tooShort: string;
    modelUnavailable: string;
    invalidRequest: string;
    rateLimited: (retryHint: string) => string;
    spendCap: string;
    upstreamUnavailable: string;
    unreachable: string;
    timeout: string;
    generic: string;
    retryButton: string;
  };
  licenceFooter: string;
  licenceFooterCompact: string;
  /** 30-day query retention notice shown under the composer (AGENTS.md rule 5). */
  privacyNotice: string;
  metricsLabel: string;
  quotaRemaining: (remaining: number, limit: number) => string;
  account: {
    accountTitle: string;
    signIn: string;
    createAccount: string;
    signOut: string;
    freePill: string;
    quotaPerDay: (limit: number) => string;
    email: string;
    password: string;
    passwordMinLabel: string;
    passwordMinMet: string;
    showPassword: string;
    hidePassword: string;
    authSubmit: string;
    resetTitle: string;
    resetPassword: string;
    resetSubmit: string;
    resetHint: string;
    resetSent: string;
    confirmEmail: string;
    confirmEmailTitle: string;
    confirmEmailBody: string;
    checkSpam: string;
    resendEmail: string;
    resendSent: string;
    backToSignIn: string;
    includesTitle: string;
    includes: string[];
    accountModalTitle: string;
    accountSection: string;
    tierFree: string;
    quotaUsed: (used: number | null, limit: number) => string;
    quotaReset: string;
    quotaUnknown: string;
    securitySection: string;
    changePasswordTitle: string;
    cancel: string;
    newPassword: string;
    confirmPassword: string;
    updatePassword: string;
    passwordTooShort: string;
    passwordMismatch: string;
    emailMismatch: string;
    passwordUpdated: string;
    sessionSection: string;
    deleteAccount: string;
    deleteWarning: string;
    deleteConfirmLabel: string;
    deleteConfirmButton: string;
    deleteCancel: string;
    deleteNotConfigured: string;
    deleteSuccess: string;
    deleteFailed: string;
    authErrors: {
      emailTaken: string;
      invalidCredentials: string;
      generic: string;
    };
  };
}

export const COPY: Record<Lang, Copy> = {
  fr: {
    heroTitle: "Par quoi commencez-vous ?",
    heroCaption: "CESEDA · Service-Public · accords bilatéraux",
    tagline:
      "Réponses sourcées sur les titres de séjour et l’autorisation de travail en France, citées à l’article.",
    newThread: "Nouveau fil",
    sessionThreads: "Fils de la session",
    sessionPrivacyHint:
      "Historique stocké localement dans votre navigateur · rien n'est envoyé au serveur",
    emptyThreads: "Vos conversations de cette session apparaîtront ici.",
    sections: {
      history: "Historique",
      historyCount: (count) => `${count} fil${count > 1 ? "s" : ""}`,
    },
    contextHeading: "Contexte",
    dossierHeading: "Dossier",
    dossierReset: "Réinitialiser le dossier",
    dossierFields: {
      nationality: "Nationalité",
      regime_id: "Régime",
      permit: "Titre",
      journey_stage: "Étape",
      city: "Ville",
      department: "Département",
      occupation: "Métier",
      salary_eur: "Salaire (EUR)",
    },
    dossierValueLabels: {
      nationality: {
        unknown: "Non précisée (auto)",
        algerian: "Algérienne (Accord 1968)",
        tunisian: "Tunisienne (Accord 1988)",
        moroccan: "Marocaine (Accord 1987)",
        eu_eea: "UE / EEE / Suisse",
        other: "Autre hors UE/EEE (CESEDA)",
      },
      regime_id: {
        algerian_1968: "Accord franco-algérien 1968",
        tunisian_1988: "Accord franco-tunisien 1988",
        moroccan_1987: "Accord franco-marocain 1987",
        eu_eea_swiss: "UE/EEE/Suisse",
        general: "Droit commun (CESEDA)",
      },
      permit: {
        student: "Étudiant",
        employee: "Salarié",
        pluriannual: "Pluriannuel",
        resident: "Carte de résident (10 ans)",
        visitor: "Visiteur",
        private_family: "Vie privée et familiale",
        receipt: "Récépissé",
        other: "Autre",
      },
      journey_stage: {
        arriving: "Arrivée & premier titre",
        renewing: "Renouvellement",
        working: "Travailler",
        finishing: "Fin d'études (RECE)",
        job_offer: "Changement de statut",
        settling: "Long séjour",
      },
    },
    deleteThread: "Supprimer ce fil",
    questionPlaceholder: "Poser une question…",
    followUpPlaceholder: "Poser une question de suivi…",
    contextTriggerLabel: "Définir votre contexte",
    nationalityLabel: SHARED_LABELS_FR.nationality,
    nationalityHint:
      "Algérie, Tunisie et Maroc disposent d’accords bilatéraux (1968, 1988, 1987) qui priment, en tout ou en partie, sur le CESEDA ; les autres nationalités suivent le droit commun.",
    nationalityOptions: {
      unknown: "Non précisée (auto)",
      algerian: "Algérienne (Accord 1968)",
      tunisian: "Tunisienne (Accord 1988)",
      moroccan: "Marocaine (Accord 1987)",
      eu_eea: "UE / EEE / Suisse",
      other: "Autre hors UE/EEE (CESEDA)",
    },
    nationalityShort: {
      unknown: "Nationalité : Auto",
      algerian: "Algérienne · Accord 1968",
      tunisian: "Tunisienne · Accord 1988",
      moroccan: "Marocaine · Accord 1987",
      eu_eea: "UE / EEE / Suisse",
      other: "CESEDA",
    },
    langFallbackNotice:
      "Langue du message non détectée — réponse affichée en français par défaut. PermiPath répond en français et en anglais : écrivez dans l’une de ces langues ou changez la langue par défaut avec le bouton FR / EN en haut à droite.",
    stageLabel: "Étape",
    stageAny: "Toutes étapes",
    stages: {
      arriving: "Arrivée & premier titre",
      renewing: "Renouvellement",
      working: "Travailler",
      finishing: "Fin d’études (RECE)",
      job_offer: "Changement de statut",
      settling: "Long séjour",
    },
    modelLabel: "Modèle",
    modelHint:
      "Choisissez le modèle de réponse (DeepSeek Flash par défaut).",
    modelOptions: {
      deepseek: "DeepSeek V4.1 Flash (défaut)",
      "mistral-5-flash": "Mistral 5 Flash",
      "mistral-large-4-0": "Mistral Large 4",
      "zai-glm-5-3": "GLM 5.3",
      "deepseek-v4-1-flash-1017": "DeepSeek Flash (Mistral)",
    },
    modelShortOptions: {
      deepseek: "DeepSeek",
      "mistral-5-flash": "Mistral 5 Flash",
      "mistral-large-4-0": "Mistral Large 4",
      "zai-glm-5-3": "GLM 5.3",
      "deepseek-v4-1-flash-1017": "DeepSeek Flash",
    },
    modelRegions: {
      deepseek: "CN",
      "mistral-5-flash": "EU",
      "mistral-large-4-0": "EU",
      "zai-glm-5-3": "EU",
      "deepseek-v4-1-flash-1017": "EU",
    },
    modelDescriptions: {
      deepseek: "Par défaut · DeepSeek V4.1 Flash",
      "mistral-5-flash": "Rapide & économique · API Mistral",
      "mistral-large-4-0": "Modèle phare · API Mistral",
      "zai-glm-5-3": "Précision maximale · API Mistral",
      "deepseek-v4-1-flash-1017": "Rapide · API Mistral",
    },
    modelWhy: "Pourquoi",
    modelWhyTitle: "Voir le benchmark des modèles sur /metrics",
    modelWhyLabel: "Pourquoi ces modèles ?",
    askButton: "Envoyer",
    askingButton: "Recherche…",
    loadingSteps: [
      "Analyse de votre situation…",
      "Vérification du régime applicable (CESEDA / accords)…",
      "Consultation de Légifrance et Service-Public…",
      "Contrôle des citations à l’article…",
    ],
    loadingTips: [
      "Astuce : chaque affirmation est vérifiée face aux textes officiels Légifrance et Service-Public, jamais à partir de forums.",
      "Astuce : pour l’Algérie, la Tunisie et le Maroc, PermiPath applique automatiquement la priorité des accords bilatéraux sur le CESEDA.",
      "Astuce : indiquez votre ville dans le panneau Contexte pour afficher votre préfecture compétente et ses liens officiels.",
      "Astuce : cliquez sur un numéro [1] dans la réponse pour consulter l’article officiel et sa date d’entrée en vigueur.",
    ],
    loadingSlowNote:
      "Le serveur Render démarre : la première réponse peut prendre environ 30 s.",
    apiWakingNotice:
      "Réveil du serveur Render en cours : la première réponse peut prendre environ 30 s.",
    apiReadyNotice: "Serveur prêt",
    briefFactCount: (n) => `${n} point${n > 1 ? "s" : ""} vérifié${n > 1 ? "s" : ""}`,
    examplesLabel: "Exemples pour démarrer",
    examples: [
      {
        category: "Travail & talent",
        short: "Passer d’étudiant à salarié à Lyon",
        icon: "briefcase",
        question:
          "J’ai un titre étudiant et une promesse d’embauche à Lyon : quelles conditions et quel salaire minimum pour passer salarié ou Passeport Talent ?",
        stage: "job_offer",
        permitType: "student",
      },
      {
        category: "Renouvellement",
        short: "Renouveler un titre étudiant sur l’ANEF",
        icon: "residence",
        question:
          "Quand et comment renouveler ma carte de séjour étudiant en ligne sur l’ANEF, quelles pièces fournir et quel est le coût ?",
        stage: "renewing",
        permitType: "student",
      },
      {
        category: "Accord bilatéral",
        short: "Accord franco-algérien : travailler en étudiant",
        icon: "treaty",
        question:
          "Ressortissant algérien avec un certificat de résidence étudiant : combien d’heures puis-je travailler et faut-il une autorisation provisoire de travail ?",
        nationality: "algerian",
        stage: "working",
        permitType: "student",
      },
      {
        category: "Après le diplôme",
        short: "Carte RECE après un master",
        icon: "graduation",
        question:
          "Quelles sont les conditions, les pièces à fournir et la durée de la carte recherche d’emploi ou création d’entreprise (RECE) après un master ?",
        stage: "finishing",
        permitType: "student",
      },
      {
        category: "Vie privée et familiale",
        short: "Titre vie privée et familiale (conjoint)",
        icon: "family",
        question:
          "Quelles conditions et quelles pièces pour obtenir une carte de séjour « vie privée et familiale » en tant que conjoint de Français ?",
      },
      {
        category: "Naturalisation",
        short: "Naturalisation par décret : conditions",
        icon: "scale",
        question:
          "Quelles sont les conditions de résidence, de langue et de ressources pour demander la naturalisation française par décret ?",
        stage: "settling",
      },
    ],
    kindLabels: {
      answer: "Réponse sourcée",
      refuse: "Hors périmètre",
      handoff: "Orientation recommandée",
      abstain: "Aucune source officielle trouvée",
    },
    governingAgreement: "Accord franco-algérien du 27 décembre 1968",
    governingAgreements: {
      algerian_1968: "Accord franco-algérien du 27 décembre 1968",
      tunisian_1988: "Accord franco-tunisien du 17 mars 1988",
      moroccan_1987: "Accord franco-marocain du 9 octobre 1987",
      eu_eea_swiss: "Libre circulation UE / EEE / Suisse",
    },
    regimeShortLabels: {
      algerian_1968: "Algérienne · Accord 1968",
      tunisian_1988: "Tunisienne · Accord 1988",
      moroccan_1987: "Marocaine · Accord 1987",
      eu_eea_swiss: "UE / EEE / Suisse",
      general: "CESEDA",
    },
    sourcesHeading: "Sources",
    answerHeading: "Réponse",
    relatedHeading: "Questions de suivi",
    showAllSources: (count) => `Voir les ${count} sources`,
    hideSources: "Masquer le détail des sources",
    copyAnswer: "Copier",
    copied: "Copié",
    exportPdf: "Exporter PDF",
    exportPdfBusy: "Création du PDF…",
    briefHeading: "Synthèse vérifiée",
    briefStatusLabels: {
      meets: "Conforme",
      fails: "Non atteint",
      not_applicable: "Non applicable",
      info: "Vérifié",
    },
    summaryHeading: "En résumé",
    legalBasisHeading: "Cadre juridique détaillé",
    legalBasisCount: (n: number) => `${n} point${n > 1 ? "s" : ""} sourcé${n > 1 ? "s" : ""}`,
    collapseLabel: "Masquer",
    expandLabel: "Afficher",
    showLegalBasis: (n: number) => `Voir le cadre juridique détaillé (${n} points sourcés)`,
    hideLegalBasis: "Masquer le cadre juridique détaillé",
    gapLabel: "Point non couvert par les textes indexés",
    clarifyLabel: "Pour préciser votre situation",
    clarifyReplyPlaceholder: "Ajouter un détail ou répondre…",
    clarifySend: "Envoyer",
    clarifyPrefix: "Précision :",
    clarifyMultiHint: "Sélectionnez vos critères ci-dessus puis cliquez sur envoyer.",
    clarifySubmitSelected: (count) =>
      `Relancer avec ${count} précision${count > 1 ? "s" : ""}`,
    streamStages: {
      routing: "Analyse de votre demande…",
      extracting: "Identification du régime applicable…",
      retrieving: "Consultation des sources officielles…",
      drafting: "Rédaction de la réponse sourcée…",
      verifying: "Vérification des citations et chiffres…",
    },
    feedbackUp: "Cette réponse vous a été utile",
    feedbackDown: "Cette réponse ne vous a pas été utile",
    verifiedRuleBadge: "Règle vérifiée",
    inForceOn: "En vigueur au",
    checkedAt: SHARED_LABELS_FR.checkedAt,
    sourceTypes: {
      law: "Code / Loi",
      treaty: SHARED_LABELS_FR.bilateralTreaty,
      fact_sheet: "Service-Public",
      case_law: "Jurisprudence",
      prefecture: SHARED_LABELS_FR.prefecture,
      tool: "API officielle",
      eu_directive: "Directive UE",
      circular: "Circulaire",
      collective_agreement: "Convention collective",
    },
    secondaryBadge: "Source secondaire",
    noticesHeading: "Mentions importantes",
    noticesCompactHint: "Information générale, pas un conseil juridique",
    handoffLinksHeading: "Ressources officielles et aide juridique",
    fallbackFollowUps: {
      arriving: [
        "Que se passe-t-il si le VLS-TS n'est pas validé dans les délais ?",
        "Comment demander une première carte de séjour avant l'expiration du visa ?",
        "Un étudiant peut-il travailler dès la validation de son VLS-TS ?",
      ],
      renewing: [
        "Quelles sont les conditions pour obtenir une carte de séjour pluriannuelle étudiant ?",
        "Quand faut-il déposer la demande de renouvellement en ligne ?",
        "Quels justificatifs de ressources sont acceptés pour le renouvellement ?",
      ],
      working: [
        "Une autorisation de travail est-elle nécessaire pour un étudiant ?",
        "Qu'est-ce qui change pour un étudiant de nationalité algérienne ?",
        "Les stages obligatoires comptent-ils dans le temps de travail étudiant ?",
      ],
      finishing: [
        "Quels diplômes donnent droit à la carte recherche d'emploi ou création d'entreprise ?",
        "Peut-on travailler à temps plein avec une carte RECE ?",
        "La carte RECE existe-t-elle pour les ressortissants algériens ?",
      ],
      job_offer: [
        "Comment passer d'un titre étudiant à un titre salarié après une promesse d'embauche ?",
        "Quelles sont les conditions du passeport talent salarié qualifié ?",
        "L'employeur doit-il demander une autorisation de travail ?",
      ],
      settling: [
        "Quelles sont les conditions d'accès à une carte de séjour pluriannuelle salarié ?",
        "Comment fonctionne le certificat de résidence algérien de longue durée ?",
        "Quelles démarches faire en cas de changement d'employeur ?",
      ],
      default: [
        "Quels documents fournir pour le renouvellement d'un titre étudiant ?",
        "Un étudiant étranger peut-il travailler pendant ses études ?",
        "Quelles règles s'appliquent aux étudiants de nationalité algérienne ?",
      ],
    },
    errors: {
      tooShort: "Veuillez saisir une question d’au moins 5 caractères (maximum 1 000).",
      modelUnavailable:
        "Ce modèle n’est pas disponible sur le serveur actuel. Choisissez un autre modèle et réessayez.",
      invalidRequest:
        "La requête n’a pas pu être traitée (contexte de conversation invalide). Démarrez une nouvelle conversation et réessayez.",
      rateLimited: (retryHint) =>
        `Limite quotidienne atteinte pour aujourd’hui. Vous pourrez poser de nouvelles questions ${retryHint}.`,
      spendCap:
        "Le plafond mensuel d’utilisation du service est atteint. Le service reprendra le mois prochain.",
      upstreamUnavailable:
        "Le service d’analyse est temporairement indisponible. Réessayez dans quelques secondes.",
      unreachable:
        "Le serveur est temporairement injoignable (il est peut-être en cours de réveil). Réessayez dans quelques secondes.",
      timeout:
        "La réponse met trop de temps à arriver (vérification approfondie en cours). Réessayez dans quelques instants.",
      generic: "Une erreur est survenue lors du traitement de votre question. Veuillez réessayer.",
      retryButton: "Réessayer",
    },
    licenceFooter: SHARED_LABELS_FR.licenceFooter,
    licenceFooterCompact: "Service-Public · Légifrance / DILA · Licence Ouverte 2.0",
    privacyNotice:
      "Vos questions sont conservées 30 jours pour améliorer la qualité des réponses. Évitez d’y saisir un nom complet ou un numéro d’identité.",
    metricsLabel: "Métriques",
    cityLabel: "Ville",
    cityPlaceholder: "Ville ou code postal…",
    cityHint:
      "Optionnel : affiche la préfecture ou sous-préfecture compétente (adresse, horaires, lien de rendez-vous).",
    cityClear: "Effacer la ville",
    cityNoResults: "Aucune commune trouvée",
    citySearching: "Recherche…",
    localOfficeHeading: "Votre préfecture compétente",
    officeTypes: {
      prefecture: SHARED_LABELS_FR.prefecture,
      sous_prefecture: SHARED_LABELS_FR.subPrefecture,
      prefecture_police: SHARED_LABELS_FR.prefectureOfPolice,
    },
    officeAppointment: SHARED_LABELS_FR.bookAppointment,
    officeWebsite: SHARED_LABELS_FR.officialWebsite,
    officeServicePublic: SHARED_LABELS_FR.servicePublicAnnuaire,
    officeFallbackLabel: "Préfecture de département",
    officeAttribution: "Source : API Géo & Annuaire de l'administration / DILA (Licence Ouverte 2.0)",
    showOfficeDetails: "Afficher la préfecture",
    hideOfficeDetails: "Masquer",
    nextStepPickCity: "Choisir ma ville",
    missingContextHeading: "Pour préciser votre situation",
    missingContextPrompts: {
      nationality:
        "Quelle est votre nationalité ? Certains accords bilatéraux (Algérie, Tunisie, Maroc) appliquent des règles spécifiques.",
      permit_type: "Quel titre de séjour détenez-vous actuellement ?",
      stage: "À quelle étape de votre séjour ou démarche en France êtes-vous ?",
      city: "Dans quelle ville ou commune résidez-vous ?",
      multi:
        "Sélectionnez vos critères ci-dessous (ou ajoutez quelques mots) puis envoyez pour cibler la réponse.",
    },
    permitTypeLabel: "Type de titre",
    permitTypeAny: "Peu importe",
    permitTypeOptions: {
      student: "Étudiant",
      employee: "Salarié",
      pluriannual: "Pluriannuel",
      resident: "Carte de résident (10 ans)",
      visitor: "Visiteur",
      private_family: "Vie privée et familiale",
      receipt: "Récépissé",
      other: SHARED_LABELS_FR.other,
    },
    quotaRemaining: (remaining, limit) =>
      `${remaining}/${limit} question${remaining > 1 ? "s" : ""} restante${remaining > 1 ? "s" : ""} aujourd’hui`,
    account: {
      accountTitle: "Compte",
      signIn: "Se connecter",
      createAccount: "Créer un compte",
      signOut: "Se déconnecter",
      freePill: "Gratuit",
      quotaPerDay: (limit) => `${limit}/j`,
      email: "Adresse e-mail",
      password: "Mot de passe",
      passwordMinLabel: "12 caractères minimum",
      passwordMinMet: "atteint",
      showPassword: "Afficher le mot de passe",
      hidePassword: "Masquer le mot de passe",
      authSubmit: "Continuer",
      resetTitle: "Réinitialiser le mot de passe",
      resetPassword: "Mot de passe oublié ?",
      resetSubmit: "Envoyer le lien de réinitialisation",
      resetHint:
        "Saisissez votre adresse e-mail : nous vous envoyons un lien pour choisir un nouveau mot de passe.",
      resetSent:
        "Si un compte existe pour cette adresse, un e-mail de réinitialisation vient d’être envoyé.",
      confirmEmail:
        "Compte créé : confirmez votre adresse e-mail via le lien envoyé, puis connectez-vous.",
      confirmEmailTitle: "Confirmez votre adresse e-mail",
      confirmEmailBody: "Un e-mail de confirmation vient d’être envoyé à",
      checkSpam: "Pensez aussi à vérifier votre dossier de courrier indésirable.",
      resendEmail: "Renvoyer l’e-mail de confirmation",
      resendSent: "E-mail de confirmation renvoyé.",
      backToSignIn: "Retour à la connexion",
      includesTitle: "Le compte gratuit inclut :",
      includes: [
        "100 questions par jour au lieu de 10",
        "Gratuit, sans carte bancaire",
        "Authentification gérée par Supabase : aucune donnée personnelle n’est stockée sur nos serveurs",
      ],
      accountModalTitle: "Mon compte",
      accountSection: "Compte et quota",
      tierFree: "Compte gratuit",
      quotaUsed: (used, limit) => `${used ?? 0}/${limit} questions aujourd’hui`,
      quotaReset: "Réinitialisation chaque jour à 00:00 UTC",
      quotaUnknown: "Quota indisponible pour le moment",
      securitySection: "Sécurité",
      changePasswordTitle: "Changer le mot de passe",
      cancel: "Annuler",
      newPassword: "Nouveau mot de passe",
      confirmPassword: "Confirmer le nouveau mot de passe",
      updatePassword: "Mettre à jour le mot de passe",
      passwordTooShort: "Le mot de passe doit contenir au moins 12 caractères.",
      passwordMismatch: "Les deux mots de passe ne correspondent pas.",
      emailMismatch: "L’adresse saisie ne correspond pas à celle du compte.",
      passwordUpdated: "Mot de passe mis à jour.",
      sessionSection: "Session et suppression",
      deleteAccount: "Supprimer mon compte",
      deleteWarning:
        "La suppression est définitive : votre compte est effacé chez Supabase Auth. Vos fils de conversation restent stockés localement dans ce navigateur.",
      deleteConfirmLabel: "Tapez votre adresse e-mail pour confirmer :",
      deleteConfirmButton: "Supprimer définitivement",
      deleteCancel: "Annuler",
      deleteNotConfigured: "La suppression de compte n’est pas activée sur ce déploiement.",
      deleteSuccess: "Votre compte a été supprimé.",
      deleteFailed: "La suppression a échoué, veuillez réessayer.",
      authErrors: {
        emailTaken: "Cette adresse e-mail est déjà utilisée.",
        invalidCredentials: "E-mail ou mot de passe incorrect.",
        generic: "Une erreur est survenue. Veuillez réessayer.",
      },
    },
  },
  en: {
    heroTitle: "Where should we start?",
    heroCaption: "CESEDA · Service-Public · bilateral treaties",
    tagline:
      "Sourced answers on French residence permits and work authorisation, cited at article level.",
    newThread: "New thread",
    sessionThreads: "Session threads",
    sessionPrivacyHint: "History stored locally in your browser · nothing sent to the server",
    emptyThreads: "Your threads from this session will appear here.",
    sections: {
      history: "History",
      historyCount: (count) => `${count} thread${count > 1 ? "s" : ""}`,
    },
    contextHeading: "Context",
    dossierHeading: "Case profile",
    dossierReset: "Reset dossier",
    dossierFields: {
      nationality: "Nationality",
      regime_id: "Regime",
      permit: "Permit",
      journey_stage: "Stage",
      city: "City",
      department: "Department",
      occupation: "Occupation",
      salary_eur: "Salary (EUR)",
    },
    dossierValueLabels: {
      nationality: {
        unknown: "Not specified (auto)",
        algerian: "Algerian (1968 Agreement)",
        tunisian: "Tunisian (1988 Agreement)",
        moroccan: "Moroccan (1987 Agreement)",
        eu_eea: "EU / EEA / Switzerland",
        other: "Other non-EU/EEA (CESEDA)",
      },
      regime_id: {
        algerian_1968: "French-Algerian Agreement 1968",
        tunisian_1988: "French-Tunisian Agreement 1988",
        moroccan_1987: "French-Moroccan Agreement 1987",
        eu_eea_swiss: "EU/EEA/Switzerland",
        general: "General rules (CESEDA)",
      },
      permit: {
        student: "Student",
        employee: "Employee",
        pluriannual: "Multi-year",
        resident: "Resident card (10-year)",
        visitor: "Visitor",
        private_family: "Private and family life",
        receipt: "Receipt",
        other: "Other",
      },
      journey_stage: {
        arriving: "Arrival & first permit",
        renewing: "Renewing",
        working: "Working",
        finishing: "Finishing studies (RECE)",
        job_offer: "Change of status",
        settling: "Long term",
      },
    },
    deleteThread: "Delete thread",
    questionPlaceholder: "Ask a question…",
    followUpPlaceholder: "Ask a follow-up…",
    contextTriggerLabel: "Set your context",
    nationalityLabel: SHARED_LABELS_EN.nationality,
    nationalityHint:
      "Algeria, Tunisia and Morocco have bilateral agreements (1968, 1988, 1987) that override the CESEDA in whole or in part; other nationalities follow the general rules.",
    nationalityOptions: {
      unknown: "Not specified (auto)",
      algerian: "Algerian (1968 Agreement)",
      tunisian: "Tunisian (1988 Agreement)",
      moroccan: "Moroccan (1987 Agreement)",
      eu_eea: "EU / EEA / Switzerland",
      other: "Other non-EU/EEA (CESEDA)",
    },
    nationalityShort: {
      unknown: "Nationality: Auto",
      algerian: "Algerian · 1968 Agreement",
      tunisian: "Tunisian · 1988 Agreement",
      moroccan: "Moroccan · 1987 Agreement",
      eu_eea: "EU / EEA / Switzerland",
      other: "CESEDA",
    },
    langFallbackNotice:
      "Prompt language not detected — answering in English by default. PermiPath supports French and English: ask in either language or change the default with the FR / EN switch at the top right.",
    stageLabel: "Stage",
    stageAny: "All stages",
    stages: {
      arriving: "Arrival & first permit",
      renewing: "Renewing",
      working: "Working",
      finishing: "Finishing (RECE)",
      job_offer: "Change of status",
      settling: "Long term",
    },
    modelLabel: "Model",
    modelHint:
      "Choose the answer model (DeepSeek Flash by default).",
    modelOptions: {
      deepseek: "DeepSeek V4.1 Flash (default)",
      "mistral-5-flash": "Mistral 5 Flash",
      "mistral-large-4-0": "Mistral Large 4",
      "zai-glm-5-3": "GLM 5.3",
      "deepseek-v4-1-flash-1017": "DeepSeek Flash (Mistral)",
    },
    modelShortOptions: {
      deepseek: "DeepSeek",
      "mistral-5-flash": "Mistral 5 Flash",
      "mistral-large-4-0": "Mistral Large 4",
      "zai-glm-5-3": "GLM 5.3",
      "deepseek-v4-1-flash-1017": "DeepSeek Flash",
    },
    modelRegions: {
      deepseek: "CN",
      "mistral-5-flash": "EU",
      "mistral-large-4-0": "EU",
      "zai-glm-5-3": "EU",
      "deepseek-v4-1-flash-1017": "EU",
    },
    modelDescriptions: {
      deepseek: "Default · DeepSeek V4.1 Flash",
      "mistral-5-flash": "Fast & low-cost · Mistral API",
      "mistral-large-4-0": "Flagship EU · Mistral API",
      "zai-glm-5-3": "Highest accuracy · Mistral API",
      "deepseek-v4-1-flash-1017": "Fast · Mistral API",
    },
    modelWhy: "Why",
    modelWhyTitle: "View model benchmark on /metrics",
    modelWhyLabel: "Why these models?",
    askButton: "Ask",
    askingButton: "Searching…",
    loadingSteps: [
      "Analyzing your question…",
      "Checking governing regime (CESEDA / treaties)…",
      "Searching Légifrance & Service-Public…",
      "Verifying article-level citations…",
    ],
    loadingTips: [
      "Tip: every legal claim is verified against official Légifrance and Service-Public texts, never from forums.",
      "Tip: for Algeria, Tunisia, and Morocco, PermiPath applies bilateral treaty precedence over the CESEDA automatically.",
      "Tip: set your city in the Context panel to display your competent prefecture and official portal links.",
      "Tip: tap any [1] badge in an answer to inspect the exact official provision and its in-force date.",
    ],
    loadingSlowNote:
      "The Render server is starting up: the first answer may take ~30s.",
    apiWakingNotice:
      "Waking up the Render server: the first response may take ~30s.",
    apiReadyNotice: "Server ready",
    briefFactCount: (n) => `${n} verified fact${n === 1 ? "" : "s"}`,
    examplesLabel: "Try asking",
    examples: [
      {
        category: "Work & talent",
        short: "Switch from student to salaried in Lyon",
        icon: "briefcase",
        question:
          "I hold a student permit with a job offer in Lyon: what conditions and salary thresholds apply to switch to salaried or Passeport Talent status?",
        stage: "job_offer",
        permitType: "student",
      },
      {
        category: "Renewal",
        short: "Renew a student permit on ANEF",
        icon: "residence",
        question:
          "When and how do I renew my student residence permit online on ANEF, what documents are required, and what are the fees?",
        stage: "renewing",
        permitType: "student",
      },
      {
        category: "Bilateral agreement",
        short: "1968 Algerian agreement: student work rules",
        icon: "treaty",
        question:
          "As an Algerian national holding a student residence certificate, how many hours can I work and do I need a provisional work authorisation?",
        nationality: "algerian",
        stage: "working",
        permitType: "student",
      },
      {
        category: "After graduation",
        short: "RECE job-search permit after a Master’s",
        icon: "graduation",
        question:
          "What are the eligibility criteria, required documents, and duration for the job-search or business-creation (RECE) permit after a Master’s degree?",
        stage: "finishing",
        permitType: "student",
      },
      {
        category: "Private & family life",
        short: "Private & family life permit (French spouse)",
        icon: "family",
        question:
          "What conditions and documents are required for a private and family life residence permit as the spouse of a French national?",
      },
      {
        category: "Naturalisation",
        short: "French naturalisation by decree",
        icon: "scale",
        question:
          "What are the residence, language, and income requirements to apply for French naturalisation by decree?",
        stage: "settling",
      },
    ],
    kindLabels: {
      answer: "Sourced answer",
      refuse: "Out of scope",
      handoff: "Referral recommended",
      abstain: "No official source found",
    },
    governingAgreement: "Franco-Algerian Agreement of 27 December 1968",
    governingAgreements: {
      algerian_1968: "Franco-Algerian Agreement of 27 December 1968",
      tunisian_1988: "Franco-Tunisian Agreement of 17 March 1988",
      moroccan_1987: "Franco-Moroccan Agreement of 9 October 1987",
      eu_eea_swiss: "EU / EEA / Swiss free movement",
    },
    regimeShortLabels: {
      algerian_1968: "Algerian · 1968 Agreement",
      tunisian_1988: "Tunisian · 1988 Agreement",
      moroccan_1987: "Moroccan · 1987 Agreement",
      eu_eea_swiss: "EU / EEA / Switzerland",
      general: "CESEDA",
    },
    sourcesHeading: "Sources",
    answerHeading: "Answer",
    relatedHeading: "Related",
    showAllSources: (count) => `View all ${count} sources`,
    hideSources: "Hide full source details",
    copyAnswer: "Copy",
    copied: "Copied",
    exportPdf: "Export PDF",
    exportPdfBusy: "Creating PDF…",
    briefHeading: "Verified Legal Brief",
    briefStatusLabels: {
      meets: "Meets",
      fails: "Below threshold",
      not_applicable: "Not applicable",
      info: "Verified",
    },
    summaryHeading: "In plain language",
    legalBasisHeading: "Official legal basis",
    legalBasisCount: (n: number) => `${n} cited clause${n === 1 ? "" : "s"}`,
    collapseLabel: "Hide",
    expandLabel: "Show",
    showLegalBasis: (n: number) => `Read full legal basis (${n} verified clauses)`,
    hideLegalBasis: "Hide full legal basis",
    gapLabel: "Not covered in indexed official texts",
    clarifyLabel: "Refine for your situation",
    clarifyReplyPlaceholder: "Add a detail or reply…",
    clarifySend: "Send",
    clarifyPrefix: "Clarification:",
    clarifyMultiHint: "Select your details above, then click send.",
    clarifySubmitSelected: (count) =>
      `Send with ${count} detail${count === 1 ? "" : "s"}`,
    streamStages: {
      routing: "Analyzing your question…",
      extracting: "Identifying governing regime…",
      retrieving: "Searching official sources…",
      drafting: "Drafting sourced answer…",
      verifying: "Verifying citations and figures…",
    },
    feedbackUp: "This answer was helpful",
    feedbackDown: "This answer was not helpful",
    verifiedRuleBadge: "Verified rule",
    inForceOn: "In force on",
    checkedAt: SHARED_LABELS_EN.checkedAt,
    sourceTypes: {
      law: "French Code",
      treaty: SHARED_LABELS_EN.bilateralTreaty,
      fact_sheet: "Service-Public",
      case_law: "Case law",
      prefecture: SHARED_LABELS_EN.prefecture,
      tool: "Official API",
      eu_directive: "EU Directive",
      circular: "Circular",
      collective_agreement: "Collective agreement",
    },
    secondaryBadge: "Secondary source",
    noticesHeading: "Important notices",
    noticesCompactHint: "General information, not legal advice",
    handoffLinksHeading: "Official resources and legal aid",
    fallbackFollowUps: {
      arriving: [
        "What happens if a student VLS-TS is not validated on time?",
        "How do I apply for my first residence card before my visa expires?",
        "Can I work once my VLS-TS is validated?",
      ],
      renewing: [
        "What are the requirements for a multi-year student residence permit?",
        "When should I submit my student permit renewal online?",
        "What proofs of financial resources are accepted for renewal?",
      ],
      working: [
        "Does an international student need a work authorisation?",
        "How do work rules differ for Algerian students?",
        "Do mandatory internships count toward student working hours?",
      ],
      finishing: [
        "Which degrees qualify for the job-search / business-creation (RECE) permit?",
        "Can I work full-time on a RECE permit?",
        "Does the RECE permit apply to Algerian nationals?",
      ],
      job_offer: [
        "How do I switch from a student permit to an employee (salarié) permit?",
        "What are the conditions for the Talent – Qualified Employee permit?",
        "Does the employer need to request a work authorisation?",
      ],
      settling: [
        "How does a multi-year employee residence permit work?",
        "What long-term residence certificates exist for Algerian nationals?",
        "What happens if I change employers?",
      ],
      default: [
        "What documents are required to renew a student residence permit?",
        "Can an international student work while studying in France?",
        "How do rules differ for Algerian nationals?",
      ],
    },
    errors: {
      tooShort: "Please enter a question between 5 and 1,000 characters.",
      modelUnavailable:
        "This model is not available on the current server. Pick another model and try again.",
      invalidRequest:
        "The request could not be processed (invalid conversation context). Start a new conversation and try again.",
      rateLimited: (retryHint) =>
        `Daily question limit reached. You can ask more questions ${retryHint}.`,
      spendCap:
        "The service's monthly usage cap has been reached. It will resume next month.",
      upstreamUnavailable:
        "The upstream model or database is temporarily unavailable. Please retry in a few seconds.",
      unreachable:
        "The API is temporarily unreachable (it may be waking up). Please retry in a few seconds.",
      timeout:
        "The answer is taking too long (deep verification in progress). Please retry in a few moments.",
      generic: "Something went wrong while answering your question. Please try again.",
      retryButton: "Retry",
    },
    licenceFooter: SHARED_LABELS_EN.licenceFooter,
    licenceFooterCompact: "Service-Public · Légifrance / DILA · Licence Ouverte 2.0",
    privacyNotice:
      "Queries are kept for 30 days to improve accuracy. Avoid entering full names or ID numbers.",
    metricsLabel: "Metrics",
    cityLabel: "City",
    cityPlaceholder: "City or postal code…",
    cityHint:
      "Optional: displays your competent prefecture or sub-prefecture (address, hours, appointment link).",
    cityClear: "Clear city",
    cityNoResults: "No commune found",
    citySearching: "Searching…",
    localOfficeHeading: "Your competent prefecture",
    officeTypes: {
      prefecture: SHARED_LABELS_EN.prefecture,
      sous_prefecture: SHARED_LABELS_EN.subPrefecture,
      prefecture_police: SHARED_LABELS_EN.prefectureOfPolice,
    },
    officeAppointment: "Book appointment",
    officeWebsite: SHARED_LABELS_EN.officialWebsite,
    officeServicePublic: "Service-Public Directory",
    officeFallbackLabel: "Departmental prefecture",
    officeAttribution: "Source: API Géo & Annuaire de l'administration / DILA (Licence Ouverte 2.0)",
    showOfficeDetails: "Show prefecture details",
    hideOfficeDetails: "Hide",
    nextStepPickCity: "Pick my city",
    missingContextHeading: "Refine for your situation",
    missingContextPrompts: {
      nationality:
        "What is your nationality? Certain bilateral agreements (Algeria, Tunisia, Morocco) apply specific rules.",
      permit_type: "Which residence permit do you currently hold?",
      stage: "Which stage of your stay or application in France are you at?",
      city: "Which city or commune do you live in?",
      multi:
        "Select your details below (or add a short note), then send to narrow down the answer.",
    },
    permitTypeLabel: "Permit type",
    permitTypeAny: "Any",
    permitTypeOptions: {
      student: "Student",
      employee: "Employee",
      pluriannual: "Multi-year",
      resident: "Resident card (10-year)",
      visitor: "Visitor",
      private_family: "Private and family life",
      receipt: "Receipt",
      other: SHARED_LABELS_EN.other,
    },
    quotaRemaining: (remaining, limit) =>
      `${remaining}/${limit} question${remaining === 1 ? "" : "s"} left today`,
    account: {
      accountTitle: "Account",
      signIn: "Sign in",
      createAccount: "Create account",
      signOut: "Sign out",
      freePill: "Free",
      quotaPerDay: (limit) => `${limit}/day`,
      email: "Email address",
      password: "Password",
      passwordMinLabel: "12 characters minimum",
      passwordMinMet: "met",
      showPassword: "Show password",
      hidePassword: "Hide password",
      authSubmit: "Continue",
      resetTitle: "Reset your password",
      resetPassword: "Forgot password?",
      resetSubmit: "Send reset link",
      resetHint: "Enter your email address and we will send you a link to choose a new password.",
      resetSent: "If an account exists for this address, a reset email has just been sent.",
      confirmEmail: "Account created: confirm your email via the link we sent, then sign in.",
      confirmEmailTitle: "Confirm your email address",
      confirmEmailBody: "A confirmation email was just sent to",
      checkSpam: "Also check your spam or junk folder.",
      resendEmail: "Resend confirmation email",
      resendSent: "Confirmation email resent.",
      backToSignIn: "Back to sign in",
      includesTitle: "The free account includes:",
      includes: [
        "100 questions per day instead of 10",
        "Free, no credit card required",
        "Authentication handled by Supabase: no personal data stored on our servers",
      ],
      accountModalTitle: "My account",
      accountSection: "Account & quota",
      tierFree: "Free account",
      quotaUsed: (used, limit) => `${used ?? 0}/${limit} questions today`,
      quotaReset: "Resets every day at 00:00 UTC",
      quotaUnknown: "Quota unavailable right now",
      securitySection: "Security",
      changePasswordTitle: "Change password",
      cancel: "Cancel",
      newPassword: "New password",
      confirmPassword: "Confirm new password",
      updatePassword: "Update password",
      passwordTooShort: "The password must be at least 12 characters long.",
      passwordMismatch: "The two passwords do not match.",
      emailMismatch: "The email you typed does not match the account email.",
      passwordUpdated: "Password updated.",
      sessionSection: "Session & deletion",
      deleteAccount: "Delete my account",
      deleteWarning:
        "Deletion is permanent: your account is removed from Supabase Auth. Your threads stay stored locally in this browser.",
      deleteConfirmLabel: "Type your email address to confirm:",
      deleteConfirmButton: "Delete permanently",
      deleteCancel: "Cancel",
      deleteNotConfigured: "Account deletion is not enabled on this deployment.",
      deleteSuccess: "Your account has been deleted.",
      deleteFailed: "Deletion failed, please try again.",
      authErrors: {
        emailTaken: "This email address is already registered.",
        invalidCredentials: "Incorrect email or password.",
        generic: "Something went wrong. Please try again.",
      },
    },
  },
};

export function formatRetryAfter(secondsRaw: string | null, lang: Lang): string {
  const seconds = secondsRaw ? Number.parseInt(secondsRaw, 10) : Number.NaN;
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return lang === "fr" ? "demain" : "tomorrow";
  }
  const hours = Math.ceil(seconds / 3600);
  if (hours <= 1) {
    return lang === "fr" ? "dans environ 1 heure" : "in about 1 hour";
  }
  return lang === "fr" ? `dans environ ${hours} heures` : `in about ${hours} hours`;
}
