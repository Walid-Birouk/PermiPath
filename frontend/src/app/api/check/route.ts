import { NextRequest, NextResponse } from "next/server";
import { proxyBackend, readJsonBody } from "@/app/api/_backend";
import { forwardedClientIpHeaders } from "../proxy-client-ip";

/**
 * Server-side proxy for the B2B eligibility check (Phase 4, PLAN.md).
 *
 * The brand API key never reaches the browser: `PERMIPATH_API_KEY` is a server-only env
 * var (never `NEXT_PUBLIC_*`). Privacy (AGENTS.md, rule 5): request payloads are never
 * logged here — the backend already logs only metadata (brand, regime, verdict, latency).
 */
export async function POST(request: NextRequest) {
  const apiKey = process.env.PERMIPATH_API_KEY;
  if (!apiKey) {
    return NextResponse.json({ detail: "check_not_configured" }, { status: 500 });
  }

  const body = await readJsonBody(request);
  if (!body.ok) return body.response;

  // No client-supplied x-forwarded-for is forwarded verbatim: only the
  // platform-appended rightmost entry is (see ../proxy-client-ip.ts), and the
  // backend honours X-Client-IP only when X-Proxy-Secret matches its
  // INTERNAL_PROXY_SECRET. The brand API key travels server-side only.
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-API-Key": apiKey,
    ...forwardedClientIpHeaders(request),
  };

  return proxyBackend("eligibility/check", {
    method: "POST",
    headers,
    body: JSON.stringify(body.payload),
    timeoutMs: 70_000,
    unreachableStatus: 503,
    relayRetryAfter: true,
  });
}
