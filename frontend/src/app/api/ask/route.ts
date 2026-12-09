import { NextRequest, NextResponse } from "next/server";
import { forwardedClientIpHeaders } from "../proxy-client-ip";
import { createClient } from "@/lib/supabase/server";

function backendEndpoint(path: string): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL(path, base.endsWith("/") ? base : `${base}/`);
}

/** The Supabase session's access token, read from the SSR cookies; null when signed out or
 * when the Supabase env vars are unset (local dev without a project → anonymous).
 * `getUser()` validates the token with the Auth server first (and refreshes it via the
 * proxy-written cookies), so an expired/revoked session degrades to anonymous here instead
 * of forwarding a dead token. */
async function sessionAccessToken(): Promise<string | null> {
  if (!process.env.NEXT_PUBLIC_SUPABASE_URL || !process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY) {
    return null;
  }
  const supabase = await createClient();
  const {
    data: { user },
  } = await supabase.auth.getUser();
  if (!user) return null;
  const {
    data: { session },
  } = await supabase.auth.getSession();
  return session?.access_token ?? null;
}

export async function POST(request: NextRequest) {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "invalid_json" }, { status: 400 });
  }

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

  let upstream: Response;
  try {
    upstream = await fetch(backendEndpoint("ask"), {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      cache: "no-store",
      signal: AbortSignal.timeout(70_000),
    });
  } catch {
    return NextResponse.json({ detail: "backend_unreachable" }, { status: 502 });
  }

  const responseHeaders = new Headers();
  const retryAfter = upstream.headers.get("retry-after");
  if (retryAfter) {
    responseHeaders.set("Retry-After", retryAfter);
  }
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
