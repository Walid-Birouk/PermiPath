export type Lang = "fr" | "en";
export type Nationality = "unknown" | "other" | "algerian";
export type ModelId = "mistral-medium-2604" | "deepseek-v4-1-flash-1017";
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

export interface AskResponse {
  kind: "answer" | "refuse" | "handoff" | "abstain";
  lang: Lang;
  lang_detected?: boolean;
  model?: string | null;
  sentences: AnswerSentence[];
  blocks?: AnswerBlock[];
  follow_ups?: string[];
  next_question?: string | null;
  local_office?: LocalOffice | null;
  tool_cards?: ToolCard[];
  sources: SourceItem[];
  notices: string[];
  governing: "agreement" | "general" | null;
  reason: string | null;
  abstain_reason: string | null;
}

export interface StarterExample {
  category: string;
  question: string;
  nationality?: Nationality;
  stage?: JourneyStage;
}

export interface Copy {
  heroTitle: string;
  tagline: string;
  trustPoints: [string, string, string];
  newThread: string;
  sessionThreads: string;
  sessionPrivacyHint: string;
  emptyThreads: string;
  deleteThread: string;
  questionPlaceholder: string;
  followUpPlaceholder: string;
  sendHint: string;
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
  localOfficeHeading: string;
  officeTypes: Record<LocalOffice["office_type"], string>;
  officeAppointment: string;
  officeWebsite: string;
  officeServicePublic: string;
  officeFallbackLabel: string;
  officeAttribution: string;
  nextStepPickCity: string;
  modelLabel: string;
  modelHint: string;
  modelOptions: Record<ModelId, string>;
  askButton: string;
  askingButton: string;
  loadingSteps: [string, string, string];
  loadingSlowNote: string;
  examplesLabel: string;
  examples: StarterExample[];
  kindLabels: Record<AskResponse["kind"], string>;
  governingAgreement: string;
  sourcesHeading: string;
  answerHeading: string;
  relatedHeading: string;
  showAllSources: (count: number) => string;
  hideSources: string;
  copyAnswer: string;
  copied: string;
  verifiedRuleBadge: string;
  inForceOn: string;
  checkedAt: string;
  sourceTypes: Record<string, string>;
  secondaryBadge: string;
  noticesHeading: string;
  fallbackFollowUps: Record<JourneyStage | "default", string[]>;
  errors: {
    tooShort: string;
    rateLimited: (retryHint: string) => string;
    spendCap: string;
    upstreamUnavailable: string;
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
      "Interrogez le CESEDA, Service-Public.gouv.fr et l’accord franco-algérien de 1968 — réponses vérifiées, sans conseil juridique.",
    trustPoints: [
      "Sources officielles uniquement",
      "Citations vérifiées à l’article",
      "Session locale · zéro historique conservé",
    ],
    newThread: "Nouveau fil",
    sessionThreads: "Fils de la session",
    sessionPrivacyHint: "En mémoire uniquement · effacé à la fermeture",
    emptyThreads: "Vos conversations de cette session apparaîtront ici.",
    deleteThread: "Supprimer ce fil",
    questionPlaceholder:
      "Posez une question sur votre titre de séjour étudiant en France…",
    followUpPlaceholder: "Poser une question de suivi…",
    sendHint: "Entrée pour envoyer · Maj+Entrée pour un retour à la ligne",
    nationalityLabel: "Nationalité",
    nationalityHint:
      "Les ressortissants algériens relèvent de l’accord franco-algérien de 1968 (règles distinctes du CESEDA).",
    nationalityOptions: {
      unknown: "Non précisée (auto)",
      other: "Autre hors UE/EEE (CESEDA)",
      algerian: "Algérienne (Accord 1968)",
    },
    nationalityShort: {
      unknown: "Nationalité : Auto",
      other: "CESEDA",
      algerian: "Algérienne · Accord 1968",
    },
    langFallbackNotice:
      "Langue du message non détectée — réponse affichée en français par défaut. PermiPath répond en français et en anglais : écrivez dans l’une de ces langues ou changez la langue par défaut avec le bouton FR / EN en haut à droite.",
    stageLabel: "Étape",
    stageAny: "Toutes étapes",
    stages: {
      arriving: "Arrivée (VLS-TS)",
      renewing: "Renouvellement",
      working: "Travailler",
      finishing: "Fin d’études (RECE)",
      job_offer: "Changement de statut",
      settling: "Long séjour",
    },
    modelLabel: "Modèle",
    modelHint:
      "Tous les modèles sont hébergés sur l’API Mistral UE. DeepSeek Flash est ~5× moins cher.",
    modelOptions: {
      "mistral-medium-2604": "Mistral Medium (défaut)",
      "deepseek-v4-1-flash-1017": "DeepSeek Flash (UE · éco)",
    },
    askButton: "Envoyer",
    askingButton: "Recherche…",
    loadingSteps: [
      "Analyse du cadre juridique et du régime",
      "Recherche dans Légifrance et Service-Public.gouv.fr",
      "Vérification des citations et des chiffres officiels",
    ],
    loadingSlowNote: "Vérification approfondie des sources officielles en cours…",
    examplesLabel: "Exemples pour démarrer",
    examples: [
      {
        category: "Renouvellement",
        question: "Quels documents faut-il fournir pour renouveler une carte de séjour étudiant ?",
        stage: "renewing",
      },
      {
        category: "Travail étudiant",
        question: "Un étudiant étranger peut-il travailler pendant ses études ?",
        stage: "working",
      },
      {
        category: "Accord 1968",
        question: "Un étudiant algérien peut-il travailler pendant ses études ?",
        nationality: "algerian",
        stage: "working",
      },
      {
        category: "Après le diplôme",
        question:
          "Comment demander la carte recherche d’emploi ou création d’entreprise après un master ?",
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
    sourcesHeading: "Sources",
    answerHeading: "Réponse",
    relatedHeading: "Questions de suivi",
    showAllSources: (count) => `Voir les ${count} sources`,
    hideSources: "Masquer le détail des sources",
    copyAnswer: "Copier",
    copied: "Copié",
    verifiedRuleBadge: "Règle vérifiée",
    inForceOn: "En vigueur au",
    checkedAt: "Vérifiée le",
    sourceTypes: {
      law: "CESEDA",
      treaty: "Accord bilatéral",
      fact_sheet: "Service-Public",
      case_law: "Jurisprudence",
      prefecture: "Préfecture",
      tool: "API officielle",
      eu_directive: "Directive UE",
      circular: "Circulaire",
      collective_agreement: "Convention collective",
    },
    secondaryBadge: "Source secondaire",
    noticesHeading: "Mentions importantes",
    fallbackFollowUps: {
      arriving: [
        "Que se passe-t-il si le VLS-TS n'est pas validé dans les délais ?",
        "Comment demander une première carte de séjour avant l'expiration du visa ?",
        "Un étudiant peut-il travailler dès la validation de son VLS-TS ?",
      ],
      renewing: [
        "Quelles sont les conditions pour obtenir une carte de séjour pluriannuelle étudiant ?",
        "Quand faut-il déposer la demande de renouvellement en ligne ?",
        "Quels justificatifs de ressources sont acceptés pour le renouvellement ?",
      ],
      working: [
        "Une autorisation de travail est-elle nécessaire pour un étudiant ?",
        "Qu'est-ce qui change pour un étudiant de nationalité algérienne ?",
        "Les stages obligatoires comptent-ils dans le temps de travail étudiant ?",
      ],
      finishing: [
        "Quels diplômes donnent droit à la carte recherche d'emploi ou création d'entreprise ?",
        "Peut-on travailler à temps plein avec une carte RECE ?",
        "La carte RECE existe-t-elle pour les ressortissants algériens ?",
      ],
      job_offer: [
        "Comment passer d'un titre étudiant à un titre salarié après une promesse d'embauche ?",
        "Quelles sont les conditions du passeport talent salarié qualifié ?",
        "L'employeur doit-il demander une autorisation de travail ?",
      ],
      settling: [
        "Quelles sont les conditions d'accès à une carte de séjour pluriannuelle salarié ?",
        "Comment fonctionne le certificat de résidence algérien de longue durée ?",
        "Quelles démarches faire en cas de changement d'employeur ?",
      ],
      default: [
        "Quels documents fournir pour le renouvellement d'un titre étudiant ?",
        "Un étudiant étranger peut-il travailler pendant ses études ?",
        "Quelles règles s'appliquent aux étudiants de nationalité algérienne ?",
      ],
    },
    errors: {
      tooShort: "Veuillez saisir une question d’au moins 5 caractères (maximum 1 000).",
      rateLimited: (retryHint) =>
        `Limite quotidienne atteinte pour aujourd’hui. Vous pourrez poser de nouvelles questions ${retryHint}.`,
      spendCap:
        "Le plafond mensuel d’utilisation du service est atteint. Le service reprendra le mois prochain.",
      upstreamUnavailable:
        "Le service d’analyse est temporairement indisponible. Réessayez dans quelques secondes.",
      unreachable:
        "Le serveur est temporairement injoignable (il est peut-être en cours de réveil). Réessayez dans quelques secondes.",
      generic: "Une erreur est survenue lors du traitement de votre question. Veuillez réessayer.",
      retryButton: "Réessayer",
    },
    licenceFooter:
      "Sources publiques sous Licence Ouverte 2.0 : Service-Public.gouv.fr / DILA, Légifrance / DILA et Annuaire de l'administration / DILA.",
    cityLabel: "Ville",
    cityPlaceholder: "Ville ou code postal…",
    cityHint:
      "Optionnel : affiche la préfecture ou sous-préfecture compétente (adresse, horaires, lien de rendez-vous).",
    cityClear: "Effacer la ville",
    cityNoResults: "Aucune commune trouvée",
    localOfficeHeading: "Votre préfecture compétente",
    officeTypes: {
      prefecture: "Préfecture",
      sous_prefecture: "Sous-préfecture",
      prefecture_police: "Préfecture de police",
    },
    officeAppointment: "Prendre rendez-vous",
    officeWebsite: "Site officiel",
    officeServicePublic: "Fiche Annuaire Service-Public",
    officeFallbackLabel: "Préfecture de département",
    officeAttribution: "Source : API Géo & Annuaire de l'administration / DILA (Licence Ouverte 2.0)",
    nextStepPickCity: "Choisir ma ville",
  },
  en: {
    heroTitle: "French student residence permit rules, cited at article level.",
    tagline:
      "Search CESEDA, Service-Public.gouv.fr, and the 1968 Franco-Algerian Agreement — verified official answers, never legal advice.",
    trustPoints: [
      "Official sources only",
      "Article-level citations",
      "Local session · zero stored history",
    ],
    newThread: "New thread",
    sessionThreads: "Session threads",
    sessionPrivacyHint: "In-memory only · cleared when you close this tab",
    emptyThreads: "Your threads from this session will appear here.",
    deleteThread: "Delete thread",
    questionPlaceholder: "Ask anything about French student residence permits…",
    followUpPlaceholder: "Ask a follow-up question…",
    sendHint: "Enter to send · Shift+Enter for new line",
    nationalityLabel: "Nationality",
    nationalityHint:
      "Algerian nationals are governed by the 1968 Franco-Algerian Agreement rather than general CESEDA rules.",
    nationalityOptions: {
      unknown: "Not specified (auto)",
      other: "Other non-EU/EEA (CESEDA)",
      algerian: "Algerian (1968 Agreement)",
    },
    nationalityShort: {
      unknown: "Nationality: Auto",
      other: "CESEDA",
      algerian: "Algerian · 1968 Agreement",
    },
    langFallbackNotice:
      "Prompt language not detected — answering in English by default. PermiPath supports French and English: ask in either language or change the default with the FR / EN switch at the top right.",
    stageLabel: "Stage",
    stageAny: "All stages",
    stages: {
      arriving: "Arriving (VLS-TS)",
      renewing: "Renewing",
      working: "Working",
      finishing: "Finishing (RECE)",
      job_offer: "Change of status",
      settling: "Long term",
    },
    modelLabel: "Model",
    modelHint:
      "Both models run on Mistral's EU API. DeepSeek Flash is ~5× cheaper per question.",
    modelOptions: {
      "mistral-medium-2604": "Mistral Medium (default)",
      "deepseek-v4-1-flash-1017": "DeepSeek Flash (EU · eco)",
    },
    askButton: "Ask",
    askingButton: "Searching…",
    loadingSteps: [
      "Checking legal scope and applicable regime",
      "Searching Légifrance and Service-Public.gouv.fr",
      "Verifying article citations and official figures",
    ],
    loadingSlowNote: "Cross-checking article-level citations…",
    examplesLabel: "Try asking",
    examples: [
      {
        category: "Renewal",
        question: "What documents are required to renew a student residence permit?",
        stage: "renewing",
      },
      {
        category: "Student work",
        question: "Can an international student work while studying in France?",
        stage: "working",
      },
      {
        category: "1968 Agreement",
        question: "Can an Algerian student work while studying in France?",
        nationality: "algerian",
        stage: "working",
      },
      {
        category: "After graduation",
        question:
          "How can I apply for the job-search / business-creation permit after a master's degree?",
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
    sourcesHeading: "Sources",
    answerHeading: "Answer",
    relatedHeading: "Related",
    showAllSources: (count) => `View all ${count} sources`,
    hideSources: "Hide full source details",
    copyAnswer: "Copy",
    copied: "Copied",
    verifiedRuleBadge: "Verified rule",
    inForceOn: "In force on",
    checkedAt: "Checked",
    sourceTypes: {
      law: "CESEDA",
      treaty: "Bilateral treaty",
      fact_sheet: "Service-Public",
      case_law: "Case law",
      prefecture: "Prefecture",
      tool: "Official API",
      eu_directive: "EU Directive",
      circular: "Circular",
      collective_agreement: "Collective agreement",
    },
    secondaryBadge: "Secondary source",
    noticesHeading: "Important notices",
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
      rateLimited: (retryHint) =>
        `Daily question limit reached. You can ask more questions ${retryHint}.`,
      spendCap:
        "The service's monthly usage cap has been reached. It will resume next month.",
      upstreamUnavailable:
        "The upstream model or database is temporarily unavailable. Please retry in a few seconds.",
      unreachable:
        "The API is temporarily unreachable (it may be waking up). Please retry in a few seconds.",
      generic: "Something went wrong while answering your question. Please try again.",
      retryButton: "Retry",
    },
    licenceFooter:
      "Public sources under Licence Ouverte 2.0: Service-Public.gouv.fr / DILA, Légifrance / DILA, and Annuaire de l'administration / DILA.",
    cityLabel: "City",
    cityPlaceholder: "City or postal code…",
    cityHint:
      "Optional: displays your competent prefecture or sub-prefecture (address, hours, appointment link).",
    cityClear: "Clear city",
    cityNoResults: "No commune found",
    localOfficeHeading: "Your competent prefecture",
    officeTypes: {
      prefecture: "Prefecture",
      sous_prefecture: "Sub-prefecture",
      prefecture_police: "Prefecture of Police",
    },
    officeAppointment: "Book appointment",
    officeWebsite: "Official website",
    officeServicePublic: "Service-Public Directory",
    officeFallbackLabel: "Departmental prefecture",
    officeAttribution: "Source: API Géo & Annuaire de l'administration / DILA (Licence Ouverte 2.0)",
    nextStepPickCity: "Pick my city",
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
