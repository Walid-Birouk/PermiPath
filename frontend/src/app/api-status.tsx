import { connection } from "next/server";

function backendHealthUrl(): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL("health", base.endsWith("/") ? base : `${base}/`);
}

async function fetchHealth(): Promise<boolean> {
  try {
    const response = await fetch(backendHealthUrl(), { cache: "no-store" });
    return response.ok;
  } catch {
    return false;
  }
}

export async function ApiStatus() {
  await connection();
  const healthy = await fetchHealth();
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
      <span
        className={`h-2 w-2 rounded-full ${
          healthy ? "bg-emerald-500" : "bg-amber-500 animate-pulse"
        }`}
        aria-hidden="true"
      />
      {healthy ? "API online" : "API waking up"}
    </span>
  );
}
