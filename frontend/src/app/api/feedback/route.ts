import { NextRequest, NextResponse } from "next/server";
import { forwardedClientIpHeaders } from "../proxy-client-ip";
import { createClient } from "@/lib/supabase/server";

function backendEndpoint(path: string): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL(path, base.endsWith("/") ? base : `${base}/`);
}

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

/** POST {query_log_id, feedback: "up"|"down"} -> upstream POST /feedback. The proxy relays
 *  only the typed fields; the Supabase access token (from the session cookies) is forwarded
 *  as a Bearer header when present, plus the client-IP forwarding headers (see
 *  ../proxy-client-ip.ts). */
export async function POST(request: NextRequest) {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "invalid_json" }, { status: 400 });
  }

  const body = (payload ?? {}) as Record<string, unknown>;
  const queryLogId = body.query_log_id;
  const feedback = body.feedback;
  if (
    typeof queryLogId !== "number" ||
    !Number.isInteger(queryLogId) ||
    queryLogId <= 0 ||
    (feedback !== "up" && feedback !== "down")
  ) {
    return NextResponse.json({ detail: "invalid_feedback" }, { status: 400 });
  }

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...forwardedClientIpHeaders(request),
  };
  const accessToken = await sessionAccessToken();
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  let upstream: Response;
  try {
    upstream = await fetch(backendEndpoint("feedback"), {
      method: "POST",
      headers,
      body: JSON.stringify({ query_log_id: queryLogId, feedback }),
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
  } catch {
    return NextResponse.json({ detail: "backend_unreachable" }, { status: 502 });
  }

  const text = await upstream.text();
  try {
    const data: unknown = JSON.parse(text);
    return NextResponse.json(data, { status: upstream.status });
  } catch {
    return NextResponse.json({ detail: "invalid_upstream_response" }, { status: 502 });
  }
}
