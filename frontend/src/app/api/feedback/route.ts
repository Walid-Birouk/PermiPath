import { NextRequest, NextResponse } from "next/server";
import { proxyBackend, readJsonBody, sessionAccessToken } from "@/app/api/_backend";
import { forwardedClientIpHeaders } from "../proxy-client-ip";

/** POST {query_log_id, feedback: "up"|"down", feedback_token} -> upstream POST /feedback.
 *  The proxy relays only the typed fields; the `feedback_token` is the per-row HMAC the
 *  backend's /ask returned and POST /feedback requires (401 without it). The Supabase
 *  access token (from the session cookies) is forwarded as a Bearer header when present,
 *  plus the client-IP forwarding headers (see ../proxy-client-ip.ts), so the backend's
 *  per-IP FeedbackGuard keys on the end user, not on this Next.js proxy. */
export async function POST(request: NextRequest) {
  const body = await readJsonBody(request);
  if (!body.ok) return body.response;

  const payload = (body.payload ?? {}) as Record<string, unknown>;
  const queryLogId = payload.query_log_id;
  const feedback = payload.feedback;
  const feedbackToken = payload.feedback_token;
  if (
    typeof queryLogId !== "number" ||
    !Number.isInteger(queryLogId) ||
    queryLogId <= 0 ||
    (feedback !== "up" && feedback !== "down") ||
    typeof feedbackToken !== "string" ||
    feedbackToken.length === 0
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
    body: JSON.stringify({
      query_log_id: queryLogId,
      feedback,
      feedback_token: feedbackToken,
    }),
    timeoutMs: 10_000,
  });
}
