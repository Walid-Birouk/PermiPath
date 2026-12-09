import { NextRequest } from "next/server";
import { proxyBackend, sessionAccessToken } from "@/app/api/_backend";
import { forwardedClientIpHeaders } from "../proxy-client-ip";

/** `GET /api/quota` → backend `GET /quota`: the caller's read-only daily quota
 *  ({tier, limit, used, remaining}). Forwards the Supabase access token (read from the
 *  session cookies server-side, never from the client) so signed-in users get the account
 *  tier, and the same trusted client-IP headers as /api/ask so anonymous visitors resolve
 *  to their own IP-hash bucket. */
export async function GET(request: NextRequest) {
  const headers: Record<string, string> = {
    ...forwardedClientIpHeaders(request),
  };
  const accessToken = await sessionAccessToken();
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  return proxyBackend("quota", { headers, timeoutMs: 5_000 });
}
