import type { Metadata } from "next";

import metricsData from "./data.json";
import { MetricsClient, MetricsSnapshot } from "./metrics-client";

export const metadata: Metadata = {
  title: "Metrics & Costs | PermiPath",
  description:
    "Verified accuracy benchmarks across official French immigration sources and live API running costs for PermiPath.",
};

export default function MetricsPage() {
  return <MetricsClient data={metricsData as MetricsSnapshot} />;
}
