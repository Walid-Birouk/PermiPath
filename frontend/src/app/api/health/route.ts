import { proxyBackend } from "@/app/api/_backend";

/** Lightweight server-side proxy for backend liveness (`GET /health`).
 *  Called on mount to wake Render cold starts and display an honest readiness notice. */
export async function GET() {
  return proxyBackend("health", { timeoutMs: 4_000 });
}
