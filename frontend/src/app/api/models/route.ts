import { proxyBackend } from "@/app/api/_backend";

/** Server-side proxy for the backend model catalog (`GET /models`): the frontend reads
 *  the default answer model and the EU/CN region badges from here instead of hardcoding
 *  them. No client-supplied x-forwarded-for is forwarded (client XFF is spoofable). */
export async function GET() {
  return proxyBackend("models", { timeoutMs: 5_000 });
}
