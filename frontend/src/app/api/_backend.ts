/**
 * Shared helpers for the `/api/*` server-side proxies to the FastAPI backend.
 *
 * This file lives in a `_`-prefixed name, which the App Router treats as private
 * (never routable), so it can be colocated next to the route handlers.
 */
import { NextRequest, NextResponse } from "next/server";

import { supabaseConfig } from "@/lib/supabase/config";
import { createClient } from "@/lib/supabase/server";

/** Resolve a backend path against BACKEND_URL (or API_URL, default local dev). */
export function backendEndpoint(path: string): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL(path, base.endsWith("/") ? base : `${base}/`);
}

/** The Supabase session's access token, read from the SSR cookies; null when signed out or
 * when the Supabase env vars are unset or malformed (local dev without a project, or a bad
 * value on the host → anonymous; supabase-js would throw on an invalid URL, so the check
 * goes through supabaseConfig()).
 * Next.js `src/proxy.ts` (`updateSession`) already calls `supabase.auth.getUser()` and writes
 * refreshed cookies onto the inbound request before Route Handlers run, and FastAPI verifies
 * the forwarded Bearer JWT cryptographically via JWKS (`app/supabase_auth.py`), so reading
 * `getSession()` here avoids a duplicate Auth-server RTT on every `/api/ask` and `/api/quota`. */
export async function sessionAccessToken(): Promise<string | null> {
  if (!supabaseConfig()) {
    return null;
  }
  const supabase = await createClient();
  const {
    data: { session },
  } = await supabase.auth.getSession();
  return session?.access_token ?? null;
}

/** Result of {@link readJsonBody}: either the parsed payload, or the 400 response to return. */
export type JsonBody =
  | { ok: true; payload: unknown }
  | { ok: false; response: NextResponse };

/** Read and JSON-parse the request body; a malformed body yields `invalid_json` (400). */
export async function readJsonBody(request: NextRequest): Promise<JsonBody> {
  try {
    return { ok: true, payload: await request.json() };
  } catch {
    return {
      ok: false,
      response: NextResponse.json({ detail: "invalid_json" }, { status: 400 }),
    };
  }
}

export interface ProxyBackendOptions {
  method?: "GET" | "POST";
  headers?: Record<string, string>;
  /** Pre-serialized request body (JSON.stringify at the call site). */
  body?: string;
  timeoutMs: number;
  /** Status of the `backend_unreachable` response (default 502; /api/check uses 503). */
  unreachableStatus?: number;
  /** Relay the upstream `Retry-After` header (/api/ask, /api/check). */
  relayRetryAfter?: boolean;
  /** Relay the upstream daily-quota headers `X-Quota-*` (/api/ask). */
  relayQuotaHeaders?: boolean;
  /** Lenient mode (/api/locations): unreachable, non-ok or unparsable upstream responses all
   *  yield this fallback, and an ok parsable body is relayed with status 200. */
  fallback?: NextResponse;
}

/**
 * Proxy one request to the backend: fetch (no-store, abort timeout) + on network failure
 * answer `backend_unreachable` (or `fallback`), otherwise relay the upstream status and
 * JSON body — answering `invalid_upstream_response` (502) when the body is not JSON —
 * optionally forwarding `Retry-After` and the `X-Quota-*` headers.
 */
export async function proxyBackend(
  path: string | URL,
  options: ProxyBackendOptions,
): Promise<NextResponse> {
  const {
    method = "GET",
    headers,
    body,
    timeoutMs,
    unreachableStatus = 502,
    relayRetryAfter = false,
    relayQuotaHeaders = false,
    fallback,
  } = options;
  const url = typeof path === "string" ? backendEndpoint(path) : path;

  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method,
      headers,
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (error) {
    // `AbortSignal.timeout` aborts with a TimeoutError DOMException: that is OUR proxy
    // timeout firing, not a dead backend — answer 504 `backend_timeout` so the UI can
    // tell a slow upstream apart from an unreachable one (502 stays for connection
    // failures, via `unreachableStatus`).
    const timedOut = error instanceof DOMException && error.name === "TimeoutError";
    return (
      fallback ??
      NextResponse.json(
        { detail: timedOut ? "backend_timeout" : "backend_unreachable" },
        { status: timedOut ? 504 : unreachableStatus },
      )
    );
  }
  if (fallback && !upstream.ok) {
    return fallback;
  }

  const responseHeaders = new Headers();
  if (relayRetryAfter) {
    const retryAfter = upstream.headers.get("retry-after");
    if (retryAfter) {
      responseHeaders.set("Retry-After", retryAfter);
    }
  }
  if (relayQuotaHeaders) {
    // Daily quota counters (present on both 200 and 429 when the backend tracks them).
    for (const [header, name] of [
      ["x-quota-limit", "X-Quota-Limit"],
      ["x-quota-used", "X-Quota-Used"],
      ["x-quota-remaining", "X-Quota-Remaining"],
    ] as const) {
      const value = upstream.headers.get(header);
      if (value) {
        responseHeaders.set(name, value);
      }
    }
  }

  const text = await upstream.text();
  try {
    const data: unknown = JSON.parse(text);
    return NextResponse.json(data, {
      status: fallback ? 200 : upstream.status,
      headers: responseHeaders,
    });
  } catch {
    return (
      fallback ??
      NextResponse.json(
        { detail: "invalid_upstream_response" },
        { status: 502, headers: responseHeaders },
      )
    );
  }
}
