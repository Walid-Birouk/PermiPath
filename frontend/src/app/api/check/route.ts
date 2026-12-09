import { NextRequest, NextResponse } from "next/server";
import { forwardedClientIpHeaders } from "../proxy-client-ip";

/**
 * Server-side proxy for the B2B eligibility check (Phase 4, PLAN.md).
 *
 * The brand API key never reaches the browser: `PERMIPATH_API_KEY` is a server-only env
 * var (never `NEXT_PUBLIC_*`). Privacy (AGENTS.md, rule 5): request payloads are never
 * logged here — the backend already logs only metadata (brand, regime, verdict, latency).
 */

function backendEndpoint(path: string): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL(path, base.endsWith("/") ? base : `${base}/`);
}

export async function POST(request: NextRequest) {
  const apiKey = process.env.PERMIPATH_API_KEY;
  if (!apiKey) {
    return NextResponse.json({ detail: "check_not_configured" }, { status: 500 });
  }

  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "invalid_json" }, { status: 400 });
  }

  // No client-supplied x-forwarded-for is forwarded verbatim: only the
  // platform-appended rightmost entry is (see ../proxy-client-ip.ts), and the
  // backend honours X-Client-IP only when X-Proxy-Secret matches its
  // INTERNAL_PROXY_SECRET. The brand API key travels server-side only.
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-API-Key": apiKey,
    ...forwardedClientIpHeaders(request),
  };

  let upstream: Response;
  try {
    upstream = await fetch(backendEndpoint("eligibility/check"), {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      cache: "no-store",
      signal: AbortSignal.timeout(70_000),
    });
  } catch {
    return NextResponse.json({ detail: "backend_unreachable" }, { status: 503 });
  }

  const responseHeaders = new Headers();
  const retryAfter = upstream.headers.get("retry-after");
  if (retryAfter) {
    responseHeaders.set("Retry-After", retryAfter);
  }

  const text = await upstream.text();
  try {
    const data: unknown = JSON.parse(text);
    return NextResponse.json(data, { status: upstream.status, headers: responseHeaders });
  } catch {
    return NextResponse.json(
      { detail: "invalid_upstream_response" },
      { status: 502, headers: responseHeaders },
    );
  }
}
