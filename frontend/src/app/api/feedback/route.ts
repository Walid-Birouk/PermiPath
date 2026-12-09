import { NextRequest, NextResponse } from "next/server";
import { proxyBackend, readJsonBody, sessionAccessToken } from "@/app/api/_backend";
import { forwardedClientIpHeaders } from "../proxy-client-ip";

/** POST {query_log_id, feedback: "up"|"down"} -> upstream POST /feedback. The proxy relays
 *  only the typed fields; the Supabase access token (from the session cookies) is forwarded
 *  as a Bearer header when present, plus the client-IP forwarding headers (see
 *  ../proxy-client-ip.ts). */
export async function POST(request: NextRequest) {
  const body = await readJsonBody(request);
  if (!body.ok) return body.response;

  const payload = (body.payload ?? {}) as Record<string, unknown>;
  const queryLogId = payload.query_log_id;
  const feedback = payload.feedback;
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

  return proxyBackend("feedback", {
    method: "POST",
    headers,
    body: JSON.stringify({ query_log_id: queryLogId, feedback }),
    timeoutMs: 10_000,
  });
}
