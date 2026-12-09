/**
 * Strings shared verbatim between the main app copy (`src/app/i18n.ts`) and the /check
 * copy (`src/components/check/check-i18n.ts`) — the office / source label cluster.
 *
 * The values below are byte-identical to the copies they replace in both files, including
 * the U+202F narrow no-break space before the colon in the fr licence footer.
 * `bookAppointment` / `servicePublicAnnuaire` are shared for fr only: the /check EN copy
 * uses longer variants ("Book an appointment", "Service-Public Directory record"), and the
 * main EN copy ("Book appointment", "Service-Public Directory") keeps its own values.
 */

export const SHARED_LABELS_FR = {
  nationality: "Nationalité",
  bilateralTreaty: "Accord bilatéral",
  checkedAt: "Vérifiée le",
  prefecture: "Préfecture",
  subPrefecture: "Sous-préfecture",
  prefectureOfPolice: "Préfecture de police",
  bookAppointment: "Prendre rendez-vous",
  officialWebsite: "Site officiel",
  servicePublicAnnuaire: "Fiche Annuaire Service-Public",
  other: "Autre",
  licenceFooter:
    "Sources publiques sous Licence Ouverte 2.0 : Service-Public.gouv.fr / DILA, Légifrance / DILA et Annuaire de l'administration / DILA.",
} as const;

export const SHARED_LABELS_EN = {
  nationality: "Nationality",
  bilateralTreaty: "Bilateral treaty",
  checkedAt: "Checked",
  prefecture: "Prefecture",
  subPrefecture: "Sub-prefecture",
  prefectureOfPolice: "Prefecture of Police",
  officialWebsite: "Official website",
  other: "Other",
  licenceFooter:
    "Public sources under Licence Ouverte 2.0: Service-Public.gouv.fr / DILA, Légifrance / DILA, and Annuaire de l'administration / DILA.",
} as const;
