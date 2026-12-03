import type { Metadata } from "next";

import metricsData from "./data.json";
import { MetricsClient, MetricsSnapshot } from "./metrics-client";

export const metadata: Metadata = {
  title: "Metrics & Costs — PermiPath",
  description:
    "Live Mistral API running costs, monthly budget cap, and verified evaluation benchmarks for PermiPath.",
};

export default function MetricsPage() {
  return <MetricsClient data={metricsData as MetricsSnapshot} />;
}
