import type { Metadata } from "next";

import metricsData from "./data.json";
import { MetricsClient, MetricsSnapshot } from "./metrics-client";

export const metadata: Metadata = {
  title: "Metrics — PermiPath",
  description:
    "Public evaluation metrics for PermiPath: retrieval recall, Algerian precedence accuracy, sentence-level faithfulness, and latency.",
};

export default function MetricsPage() {
  return <MetricsClient data={metricsData as MetricsSnapshot} />;
}
