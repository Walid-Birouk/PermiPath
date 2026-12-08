import type { Metadata } from "next";

import { CheckClient } from "../../components/check/CheckClient";

export const metadata: Metadata = {
  title: "PermiPath — Hiring Pre-Check",
  description:
    "Structured eligibility check of a job offer: governing regime, salary thresholds, shortage occupation, employer and prefecture — official sources cited at article level.",
};

export default function CheckPage() {
  return <CheckClient />;
}
