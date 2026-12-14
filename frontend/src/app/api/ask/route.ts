import { NextRequest } from "next/server";
import { proxyBackend, readJsonBody, sessionAccessToken } from "@/app/api/_backend";
import { forwardedClientIpHeaders } from "../proxy-client-ip";

export const maxDuration = 120;

export async function POST(request: NextRequest) {
  const body = await readJsonBody(request);
  if (!body.ok) return body.response;
  const payload = body.payload;

  // Client-IP forwarding for the per-visitor anonymous limit (D-020): see
  // ../proxy-client-ip.ts for the trust model. Client-supplied XFF entries are
  // spoofable and never forwarded verbatim — only the platform-appended
  // rightmost entry is, and the backend honours X-Client-IP only when
  // X-Proxy-Secret matches its INTERNAL_PROXY_SECRET (hmac.compare_digest).
  // Env-gated: FORWARD_CLIENT_IP="true" (deployed frontend only); locally the
  // env stays unset and nothing is forwarded.
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...forwardedClientIpHeaders(request),
  };
  // The signed-in user's Supabase access token is forwarded as a Bearer header (read from
  // the session cookies server-side — never from the client), so accounts get their higher
  // daily limit; anonymous visitors keep the IP-hash limit.
  const accessToken = await sessionAccessToken();
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  return proxyBackend("ask", {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
    // 165s: a slow answerer call (up to 60s per attempt, 120s for the DeepSeek fallback)
    // plus retry backoff must not be cut off at the old 70s, which surfaced as a false
    // 502 "backend_unreachable". Overruns now answer 504 backend_timeout instead.
    timeoutMs: 165_000,
    relayRetryAfter: true,
    relayQuotaHeaders: true,
  });
}
