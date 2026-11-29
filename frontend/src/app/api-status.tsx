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
    <p className="text-sm text-zinc-500">
      API: {healthy ? "online" : "unreachable (it may be waking up)"}
    </p>
  );
}
