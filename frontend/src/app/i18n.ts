export type Lang = "fr" | "en";
export type Nationality = "unknown" | "other" | "algerian" | "tunisian" | "moroccan";
export type PermitType =
  | "student"
  | "employee"
  | "pluriannual"
  | "visitor"
  | "private_family"
  | "receipt"
  | "other";
export type MissingContext = "nationality" | "permit_type" | "city";

/** Selector order for the context panel. */
export const NATIONALITY_ORDER: Nationality[] = [
  "unknown",
  "algerian",
  "tunisian",
  "moroccan",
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
  "other",
];

/** Permit types offered as inline chips ("other" carries no refinement). */
export const INLINE_PERMIT_TYPES: PermitType[] = [
  "student",
  "employee",
  "pluriannual",
  "visitor",
  "private_family",
  "receipt",
];

/** ISO-3166 alpha-2 code sent as `nationality_code` for bilateral-agreement regimes. */
export const NATIONALITY_ISO: Partial<Record<Nationality, string>> = {
  algerian: "DZ",
  tunisian: "TN",
  moroccan: "MA",
};

/** Nationalities governed (wholly or partly) by a bilateral agreement. */
export function isTreatyNationality(nat: Nationality): boolean {
  return nat in NATIONALITY_ISO;
}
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

export interface AskResponse {
  kind: "answer" | "refuse" | "handoff" | "abstain";
  lang: Lang;
  lang_detected?: boolean;
  model?: string | null;
  sentences: AnswerSentence[];
  blocks?: AnswerBlock[];
  follow_ups?: string[];
  missing_context?: MissingContext[];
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

export interface GuideItem {
  id: string;
  title: string;
  blurb: string;
  needs: string[];
  starters: string[];
  stage?: JourneyStage;
}

export interface SidebarSections {
  journey: string;
  checks: string;
  scope: string;
  history: string;
  historyCount: (count: number) => string;
  needsLabel: string;
  askLabel: string;
}

export interface Copy {
  heroTitle: string;
  tagline: string;
  trustPoints: [string, string, string];
  newThread: string;
  sessionThreads: string;
  sessionPrivacyHint: string;
  emptyThreads: string;
  scopeHeading: string;
  scopeItems: string[];
  infoHeading: string;
  infoItems: string[];
  sections: SidebarSections;
  contextHeading: string;
  journeyItems: GuideItem[];
  checkItems: GuideItem[];
  deleteThread: string;
  questionPlaceholder: string;
  followUpPlaceholder: string;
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
  nextStepPickCity: string;
  missingContextHeading: string;
  missingContextHint: string;
  rerunButton: string;
  permitTypeLabel: string;
  permitTypeAny: string;
  permitTypeOptions: Record<PermitType, string>;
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
    heroTitle: "Par quoi commencez-vous ?",
    tagline:
      "Réponses sourcées sur les titres de séjour et l’autorisation de travail en France, citées à l’article.",
    trustPoints: [
      "Sources officielles uniquement",
      "Citations vérifiées à l’article",
      "Historique local · stocké uniquement dans votre navigateur",
    ],
    newThread: "Nouveau fil",
    sessionThreads: "Fils de la session",
    sessionPrivacyHint:
      "Historique stocké localement dans votre navigateur · rien n'est envoyé au serveur",
    emptyThreads: "Vos conversations de cette session apparaîtront ici.",
    scopeHeading: "Périmètre couvert",
    scopeItems: [
      "Arrivée : visa long séjour / VLS-TS",
      "Titres de séjour : étudiant, salarié, talent, visiteur, vie privée et familiale",
      "Travail : autorisation de travail, plafond d'heures étudiant, métiers en tension",
      "Famille : regroupement familial, conjoint de Français, talent (famille)",
      "Long séjour : carte de résident longue durée-UE, naturalisation, carte 10 ans",
      "Accords bilatéraux Algérie / Tunisie / Maroc et libre circulation UE/EEE/Suisse",
      "Vérifications : seuils de salaire, employeur (JEI, IDCC), préfecture compétente",
    ],
    infoHeading: "Informations utiles à partager",
    infoItems: [
      "Nationalité (accords bilatéraux : Algérie, Tunisie, Maroc…)",
      "Ville ou code postal (région, préfecture)",
      "Salaire brut et période (seuils SMIC / RECE / talent)",
      "Employeur (SIREN, SIRET ou nom : statut JEI, IDCC)",
      "Métier recherché (métier en tension dans votre région)",
    ],
    sections: {
      journey: "Mon parcours",
      checks: "Vérifications rapides",
      scope: "Périmètre & infos utiles",
      history: "Historique",
      historyCount: (count) => `${count} fil${count > 1 ? "s" : ""}`,
      needsLabel: "Infos utiles",
      askLabel: "Discuter",
    },
    contextHeading: "Contexte",
    journeyItems: [
      {
        id: "arriving",
        stage: "arriving",
        title: "Arriver en France",
        blurb: "Visa long séjour, VLS-TS étudiant, première carte de séjour.",
        needs: ["Nationalité", "Ville d'arrivée"],
        starters: [
          "Quels documents faut-il pour un visa long séjour étudiant (VLS-TS) ?",
          "Faut-il un visa ou une carte de séjour pour étudier en France plus de 3 mois ?",
        ],
      },
      {
        id: "renewing",
        stage: "renewing",
        title: "Renouveler mon titre",
        blurb: "Documents, récépissé, attestation, carte pluriannuelle.",
        needs: ["Nationalité", "Ville", "Titre actuel"],
        starters: [
          "Quels documents faut-il pour renouveler une carte de séjour étudiant ?",
          "Que faire si ma demande de renouvellement est encore en cours ?",
        ],
      },
      {
        id: "working",
        stage: "working",
        title: "Travailler pendant mes études",
        blurb: "Plafond d'heures, autorisation de travail, stage.",
        needs: ["Nationalité", "Salaire", "Ville"],
        starters: [
          "Un étudiant étranger non européen peut-il travailler en France ?",
          "Quel est le plafond d'heures de travail pour un étudiant étranger ?",
        ],
      },
      {
        id: "finishing",
        stage: "finishing",
        title: "Après mon diplôme (RECE)",
        blurb: "Carte recherche d'emploi ou création d'entreprise après les études.",
        needs: ["Niveau de diplôme", "Offre ou projet", "Ville"],
        starters: [
          "Comment obtenir la carte recherche d'emploi après un master ?",
          "Quels diplômes donnent droit à la carte RECE ?",
        ],
      },
      {
        id: "job_offer",
        stage: "job_offer",
        title: "Changer de statut",
        blurb: "Passeport talent, seuils de salaire, salarié qualifié.",
        needs: ["Salaire", "Métier", "Employeur"],
        starters: [
          "Quelles conditions pour passer au passeport talent salarié qualifié ?",
          "Une offre à 42 000 €/an suffit-elle pour le passeport talent ?",
        ],
      },
      {
        id: "settling",
        stage: "settling",
        title: "M'installer & démarches",
        blurb: "Préfecture compétente, démarches locales, 10 ans.",
        needs: ["Ville ou code postal"],
        starters: [
          "Quelle est ma préfecture compétente et ses horaires ?",
          "Quelles démarches faire à mon arrivée en France ?",
        ],
      },
    ],
    checkItems: [
      {
        id: "tension",
        title: "Métier en tension",
        blurb: "Liste officielle des métiers en tension par région (arrêté du 21 mai 2025).",
        needs: ["Métier", "Région"],
        starters: [
          "Le métier de développeur est-il en tension en Île-de-France ?",
          "Quels sont les métiers en tension dans ma région ?",
        ],
      },
      {
        id: "salary",
        title: "Salaire & seuils",
        blurb: "SMIC, seuils RECE, passeport talent, carte bleue européenne.",
        needs: ["Montant brut", "Période", "Cadre ?"],
        starters: [
          "Un salaire de 42 000 €/an atteint-il le seuil passeport talent ?",
          "Le SMIC suffit-il pour une autorisation de travail ?",
        ],
      },
      {
        id: "employer",
        title: "Vérifier un employeur",
        blurb: "Statut actif, JEI, IDCC via l'annuaire officiel des entreprises.",
        needs: ["SIREN, SIRET ou nom"],
        starters: ["L'entreprise SIREN 123456789 est-elle active et JEI ?"],
      },
      {
        id: "prefecture",
        title: "Ma préfecture",
        blurb: "Adresse, horaires et lien de rendez-vous de votre préfecture.",
        needs: ["Ville ou code postal"],
        starters: ["Quelles sont les démarches en préfecture pour mon titre de séjour ?"],
      },
    ],
    deleteThread: "Supprimer ce fil",
    questionPlaceholder: "Posez une question sur votre titre de séjour...",
    followUpPlaceholder: "Poser une question de suivi…",
    nationalityLabel: "Nationalité",
    nationalityHint:
      "Algérie, Tunisie et Maroc disposent d’accords bilatéraux (1968, 1988, 1987) qui priment, en tout ou en partie, sur le CESEDA ; les autres nationalités suivent le droit commun.",
    nationalityOptions: {
      unknown: "Non précisée (auto)",
      algerian: "Algérienne (Accord 1968)",
      tunisian: "Tunisienne (Accord 1988)",
      moroccan: "Marocaine (Accord 1987)",
      other: "Autre hors UE/EEE (CESEDA)",
    },
    nationalityShort: {
      unknown: "Nationalité : Auto",
      algerian: "Algérienne · Accord 1968",
      tunisian: "Tunisienne · Accord 1988",
      moroccan: "Marocaine · Accord 1987",
      other: "CESEDA",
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
        question:
          "Je suis étudiant marocain à Lyon, quels documents faut-il pour renouveler ma carte de séjour ?",
        stage: "renewing",
      },
      {
        category: "Travail étudiant",
        question:
          "Étudiant algérien à Paris : puis-je travailler pendant mes études, et dans quelles limites ?",
        nationality: "algerian",
        stage: "working",
      },
      {
        category: "Après le diplôme",
        question:
          "J’ai un master d’informatique et une offre à 42k à Bordeaux : la carte RECE s’applique-t-elle ?",
        stage: "finishing",
      },
      {
        category: "Métier en tension",
        question:
          "Je cherche un poste de développeur en Île-de-France : ce métier est-il en tension dans ma région ?",
        stage: "job_offer",
      },
      {
        category: "Vie privée et familiale",
        question:
          "Quelles conditions pour la carte de séjour « vie privée et familiale » en tant que conjoint de Français ?",
      },
      {
        category: "Regroupement familial",
        question:
          "Quelles conditions de durée de séjour et de ressources pour un regroupement familial en France ?",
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
    citySearching: "Recherche…",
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
    missingContextHeading: "Préciser votre situation",
    missingContextHint:
      "Sélectionnez une ou plusieurs informations, puis relancez la même question pour une réponse ciblée.",
    rerunButton: "Relancer la question",
    permitTypeLabel: "Type de titre",
    permitTypeAny: "Peu importe",
    permitTypeOptions: {
      student: "Étudiant",
      employee: "Salarié",
      pluriannual: "Pluriannuel",
      visitor: "Visiteur",
      private_family: "Vie privée et familiale",
      receipt: "Récépissé",
      other: "Autre",
    },
  },
  en: {
    heroTitle: "Where should we start?",
    tagline:
      "Sourced answers on French residence permits and work authorisation, cited at article level.",
    trustPoints: [
      "Official sources only",
      "Article-level citations",
      "Local history · stored only in your browser",
    ],
    newThread: "New thread",
    sessionThreads: "Session threads",
    sessionPrivacyHint: "History stored locally in your browser · nothing sent to the server",
    emptyThreads: "Your threads from this session will appear here.",
    scopeHeading: "What we cover",
    scopeItems: [
      "Arrival: long-stay visa / VLS-TS",
      "Residence permits: student, employee, talent, visitor, private & family life",
      "Work: work authorisation, student hour cap, shortage occupations",
      "Family: family reunification, spouse of a French national, talent (family)",
      "Long-term: EU long-term resident card, naturalisation, 10-year card",
      "Bilateral agreements Algeria / Tunisia / Morocco and EU/EEA/Swiss free movement",
      "Checks: salary thresholds, employer (JEI, IDCC), competent prefecture",
    ],
    infoHeading: "Useful details to share",
    infoItems: [
      "Nationality (bilateral agreements: Algeria, Tunisia, Morocco…)",
      "City or postal code (region, prefecture)",
      "Gross salary and period (SMIC / RECE / talent thresholds)",
      "Employer (SIREN, SIRET or name: JEI status, IDCC)",
      "Job you're targeting (shortage occupation in your region)",
    ],
    sections: {
      journey: "My journey",
      checks: "Quick checks",
      scope: "Scope & useful details",
      history: "History",
      historyCount: (count) => `${count} thread${count > 1 ? "s" : ""}`,
      needsLabel: "Useful details",
      askLabel: "Discuss",
    },
    contextHeading: "Context",
    journeyItems: [
      {
        id: "arriving",
        stage: "arriving",
        title: "Arriving in France",
        blurb: "Long-stay visa, student VLS-TS, first residence permit.",
        needs: ["Nationality", "City of arrival"],
        starters: [
          "What documents are needed for a student long-stay visa (VLS-TS)?",
          "Do I need a visa or a residence permit to study in France for over 3 months?",
        ],
      },
      {
        id: "renewing",
        stage: "renewing",
        title: "Renewing my permit",
        blurb: "Documents, receipt, certificate, multi-year card.",
        needs: ["Nationality", "City", "Current permit"],
        starters: [
          "What documents are required to renew a student residence permit?",
          "What should I do while my renewal application is still pending?",
        ],
      },
      {
        id: "working",
        stage: "working",
        title: "Working while studying",
        blurb: "Hour cap, work authorisation, internship.",
        needs: ["Nationality", "Salary", "City"],
        starters: [
          "Can a non-EU international student work in France?",
          "What is the work-hour cap for an international student?",
        ],
      },
      {
        id: "finishing",
        stage: "finishing",
        title: "After graduation (RECE)",
        blurb: "Job-search or business-creation permit after studies.",
        needs: ["Diploma level", "Offer or project", "City"],
        starters: [
          "How do I get the job-search permit after a master's degree?",
          "Which diplomas qualify for the RECE permit?",
        ],
      },
      {
        id: "job_offer",
        stage: "job_offer",
        title: "Changing status",
        blurb: "Talent passport, salary thresholds, qualified employee.",
        needs: ["Salary", "Job", "Employer"],
        starters: [
          "What are the conditions for the qualified-employee talent passport?",
          "Is a €42,000/year offer enough for the talent passport?",
        ],
      },
      {
        id: "settling",
        stage: "settling",
        title: "Settling in & procedures",
        blurb: "Competent prefecture, local steps, 10-year card.",
        needs: ["City or postal code"],
        starters: [
          "Which prefecture is competent for me, and what are its opening hours?",
          "What steps should I take when arriving in France?",
        ],
      },
    ],
    checkItems: [
      {
        id: "tension",
        title: "Shortage occupation",
        blurb: "Official list of shortage occupations by region (Order of 21 May 2025).",
        needs: ["Job", "Region"],
        starters: [
          "Is a developer job in shortage in Île-de-France?",
          "Which jobs are in shortage in my region?",
        ],
      },
      {
        id: "salary",
        title: "Salary & thresholds",
        blurb: "SMIC, RECE thresholds, talent passport, EU blue card.",
        needs: ["Gross amount", "Period", "Executive?"],
        starters: [
          "Does a €42,000/year salary meet the talent passport threshold?",
          "Is the SMIC enough for a work authorisation?",
        ],
      },
      {
        id: "employer",
        title: "Check an employer",
        blurb: "Active status, JEI, IDCC via the official company directory.",
        needs: ["SIREN, SIRET or name"],
        starters: ["Is company SIREN 123456789 active and JEI?"],
      },
      {
        id: "prefecture",
        title: "My prefecture",
        blurb: "Address, opening hours and booking link of your prefecture.",
        needs: ["City or postal code"],
        starters: ["What steps does the prefecture require for my residence permit?"],
      },
    ],
    deleteThread: "Delete thread",
    questionPlaceholder: "Ask about your French residence permit...",
    followUpPlaceholder: "Ask a follow-up question…",
    nationalityLabel: "Nationality",
    nationalityHint:
      "Algeria, Tunisia and Morocco have bilateral agreements (1968, 1988, 1987) that override the CESEDA in whole or in part; other nationalities follow the general rules.",
    nationalityOptions: {
      unknown: "Not specified (auto)",
      algerian: "Algerian (1968 Agreement)",
      tunisian: "Tunisian (1988 Agreement)",
      moroccan: "Moroccan (1987 Agreement)",
      other: "Other non-EU/EEA (CESEDA)",
    },
    nationalityShort: {
      unknown: "Nationality: Auto",
      algerian: "Algerian · 1968 Agreement",
      tunisian: "Tunisian · 1988 Agreement",
      moroccan: "Moroccan · 1987 Agreement",
      other: "CESEDA",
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
        question:
          "I'm a Moroccan student in Lyon — which documents do I need to renew my residence permit?",
        stage: "renewing",
      },
      {
        category: "Student work",
        question:
          "I'm an Algerian student in Paris — can I work while studying, and within what limits?",
        nationality: "algerian",
        stage: "working",
      },
      {
        category: "After graduation",
        question:
          "I have a master's in computer science and a €42k offer in Bordeaux — does the RECE permit apply?",
        stage: "finishing",
      },
      {
        category: "Shortage jobs",
        question:
          "I'm looking for a developer job in Île-de-France — is this occupation in shortage in my region?",
        stage: "job_offer",
      },
      {
        category: "Private & family life",
        question:
          "What are the conditions for a private and family life permit as the spouse of a French national?",
      },
      {
        category: "Family reunification",
        question:
          "What residence-duration and income conditions apply to family reunification in France?",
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
    citySearching: "Searching…",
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
    missingContextHeading: "Refine your situation",
    missingContextHint:
      "Pick one or more details, then re-run the same question for a targeted answer.",
    rerunButton: "Re-run the question",
    permitTypeLabel: "Permit type",
    permitTypeAny: "Any",
    permitTypeOptions: {
      student: "Student",
      employee: "Employee",
      pluriannual: "Multi-year",
      visitor: "Visitor",
      private_family: "Private and family life",
      receipt: "Receipt",
      other: "Other",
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
