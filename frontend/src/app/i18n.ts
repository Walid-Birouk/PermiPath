export type Lang = "fr" | "en";
export type Nationality = "unknown" | "other" | "algerian";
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
}

export interface SourceItem {
  n: number;
  ref: string;
  title: string;
  url: string;
  source_type: string;
  authority: string;
  in_force_on: string;
  in_force_from: string | NoneOrString;
  checked_at: string | NoneOrString;
  rule: string | NoneOrString;
}

type NoneOrString = string | null;

export interface AskResponse {
  kind: "answer" | "refuse" | "handoff" | "abstain";
  lang: Lang;
  sentences: AnswerSentence[];
  sources: SourceItem[];
  notices: string[];
  governing: "agreement" | "general" | null;
  reason: string | null;
  abstain_reason: string | null;
}

export interface Copy {
  heroTitle: string;
  tagline: string;
  trustPoints: [string, string, string];
  privacyNote: string;
  questionLabel: string;
  questionPlaceholder: string;
  nationalityLabel: string;
  nationalityOptions: Record<Nationality, string>;
  stageLabel: string;
  stageAny: string;
  stages: Record<JourneyStage, string>;
  askButton: string;
  askingButton: string;
  clearButton: string;
  loadingMessage: string;
  examplesLabel: string;
  examples: { question: string; nationality?: Nationality; stage?: JourneyStage }[];
  kindLabels: Record<AskResponse["kind"], string>;
  governingAgreement: string;
  sourcesHeading: string;
  inForceOn: string;
  checkedAt: string;
  sourceTypes: Record<string, string>;
  secondaryBadge: string;
  noticesHeading: string;
  errors: {
    tooShort: string;
    rateLimited: (retryHint: string) => string;
    spendCap: string;
    unreachable: string;
    generic: string;
    retryButton: string;
  };
  licenceFooter: string;
}

export const COPY: Record<Lang, Copy> = {
  fr: {
    heroTitle: "Vos démarches de titre de séjour étudiant, sourcées à l’article près.",
    tagline:
      "Règles officielles du CESEDA, de Service-Public.gouv.fr et de l’accord franco-algérien du 27 décembre 1968 — sans conseil juridique personnalisé.",
    trustPoints: [
      "Sources officielles uniquement",
      "Citations à l’article près",
      "Zéro compte · zéro historique",
    ],
    privacyNote:
      "Aucun compte requis. Vos questions ne sont jamais enregistrées ni conservées.",
    questionLabel: "Votre question",
    questionPlaceholder:
      "Ex. : Quels documents fournir pour renouveler ma carte de séjour étudiant ?",
    nationalityLabel: "Régime / nationalité",
    nationalityOptions: {
      unknown: "Non précisée",
      other: "Hors UE/EEE (CESEDA)",
      algerian: "Algérienne (Accord 1968)",
    },
    stageLabel: "Étape du parcours",
    stageAny: "Toutes",
    stages: {
      arriving: "Arrivée (VLS-TS)",
      renewing: "Renouvellement",
      working: "Travailler",
      finishing: "Fin d’études (RECE)",
      job_offer: "Changement de statut",
      settling: "Long séjour",
    },
    askButton: "Obtenir une réponse sourcée",
    askingButton: "Recherche en cours…",
    clearButton: "Nouvelle question",
    loadingMessage: "Recherche dans les sources officielles (Légifrance, Service-Public.gouv.fr)…",
    examplesLabel: "Exemples de questions",
    examples: [
      {
        question: "Quels documents faut-il fournir pour renouveler une carte de séjour étudiant ?",
        stage: "renewing",
      },
      {
        question: "Un étudiant étranger peut-il travailler pendant ses études ?",
        stage: "working",
      },
      {
        question: "Un étudiant algérien peut-il travailler pendant ses études ?",
        nationality: "algerian",
        stage: "working",
      },
      {
        question: "Comment demander la carte recherche d’emploi ou création d’entreprise après un master ?",
        stage: "finishing",
      },
    ],
    kindLabels: {
      answer: "Réponse sourcée",
      refuse: "Hors périmètre",
      handoff: "Orientation recommandée",
      abstain: "Aucune source officielle trouvée",
    },
    governingAgreement: "Accord franco-algérien du 27 décembre 1968",
    sourcesHeading: "Sources officielles citées",
    inForceOn: "En vigueur au",
    checkedAt: "Vérifiée le",
    sourceTypes: {
      law: "Loi (CESEDA)",
      treaty: "Accord international",
      fact_sheet: "Fiche Service-Public",
      case_law: "Jurisprudence",
      prefecture: "Préfecture",
    },
    secondaryBadge: "Source secondaire",
    noticesHeading: "Mentions importantes",
    errors: {
      tooShort: "Veuillez saisir une question d’au moins 5 caractères (maximum 1 000).",
      rateLimited: (retryHint) =>
        `Limite quotidienne atteinte pour aujourd’hui. Vous pourrez poser de nouvelles questions ${retryHint}.`,
      spendCap:
        "Le plafond mensuel d’utilisation du service est atteint. Le service reprendra le mois prochain.",
      unreachable:
        "Le serveur est temporairement injoignable (il est peut-être en cours de réveil). Réessayez dans quelques secondes.",
      generic: "Une erreur est survenue lors du traitement de votre question. Veuillez réessayer.",
      retryButton: "Réessayer",
    },
    licenceFooter:
      "Sources publiques sous Licence Ouverte 2.0 : Service-Public.gouv.fr / DILA et Légifrance / DILA.",
  },
  en: {
    heroTitle: "French student residence permit rules, cited at article level.",
    tagline:
      "Grounded strictly in CESEDA, Service-Public.gouv.fr, and the Franco-Algerian Agreement of 27 December 1968 — general information, never legal advice.",
    trustPoints: [
      "Official sources only",
      "Article-level citations",
      "No account · zero stored queries",
    ],
    privacyNote: "No account required. Your questions are never stored or logged.",
    questionLabel: "Your question",
    questionPlaceholder:
      "e.g. What documents are required to renew a student residence permit?",
    nationalityLabel: "Regime / nationality",
    nationalityOptions: {
      unknown: "Not specified",
      other: "Non-EU/EEA (CESEDA)",
      algerian: "Algerian (1968 Agreement)",
    },
    stageLabel: "Journey stage",
    stageAny: "All",
    stages: {
      arriving: "Arriving (VLS-TS)",
      renewing: "Renewing",
      working: "Working",
      finishing: "Finishing (RECE)",
      job_offer: "Change of status",
      settling: "Long term",
    },
    askButton: "Get sourced answer",
    askingButton: "Searching sources…",
    clearButton: "New question",
    loadingMessage: "Searching official sources (Légifrance, Service-Public.gouv.fr)…",
    examplesLabel: "Example questions",
    examples: [
      {
        question: "What documents are required to renew a student residence permit?",
        stage: "renewing",
      },
      {
        question: "Can an international student work while studying in France?",
        stage: "working",
      },
      {
        question: "Can an Algerian student work while studying in France?",
        nationality: "algerian",
        stage: "working",
      },
      {
        question: "How can I apply for the job-search / business-creation permit after a master's degree?",
        stage: "finishing",
      },
    ],
    kindLabels: {
      answer: "Sourced answer",
      refuse: "Out of scope",
      handoff: "Referral recommended",
      abstain: "No official source found",
    },
    governingAgreement: "Franco-Algerian Agreement of 27 December 1968",
    sourcesHeading: "Official sources cited",
    inForceOn: "In force on",
    checkedAt: "Last checked",
    sourceTypes: {
      law: "Law (CESEDA)",
      treaty: "Treaty",
      fact_sheet: "Service-Public sheet",
      case_law: "Case law",
      prefecture: "Prefecture",
    },
    secondaryBadge: "Secondary source",
    noticesHeading: "Important notices",
    errors: {
      tooShort: "Please enter a question between 5 and 1,000 characters.",
      rateLimited: (retryHint) =>
        `Daily question limit reached. You can ask more questions ${retryHint}.`,
      spendCap:
        "The service's monthly usage cap has been reached. It will resume next month.",
      unreachable:
        "The API is temporarily unreachable (it may be waking up). Please retry in a few seconds.",
      generic: "Something went wrong while answering your question. Please try again.",
      retryButton: "Retry",
    },
    licenceFooter:
      "Public sources under Licence Ouverte 2.0: Service-Public.gouv.fr / DILA and Légifrance / DILA.",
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
