import { NextRequest, NextResponse } from "next/server";

import { backendEndpoint, readJsonBody, sessionAccessToken } from "@/app/api/_backend";
import { forwardedClientIpHeaders } from "../../proxy-client-ip";

export const maxDuration = 120;

export async function POST(request: NextRequest) {
  const [body, accessToken] = await Promise.all([readJsonBody(request), sessionAccessToken()]);
  if (!body.ok) return body.response;

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
    ...forwardedClientIpHeaders(request),
  };
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }

  let upstream: Response;
  try {
    upstream = await fetch(backendEndpoint("ask/stream"), {
      method: "POST",
      headers,
      body: JSON.stringify(body.payload),
      cache: "no-store",
      // 115s: 5s under maxDuration=120 so Next.js returns 504 instead of a platform kill.
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(115_000)]),
    });
  } catch (error) {
    if (request.signal.aborted) {
      return new NextResponse(null, { status: 499 });
    }
    const timedOut = error instanceof DOMException && error.name === "TimeoutError";
    return NextResponse.json(
      { detail: timedOut ? "backend_timeout" : "backend_unreachable" },
      { status: timedOut ? 504 : 502 },
    );
  }

  const outHeaders = new Headers();
  for (const h of [
    "retry-after",
    "x-quota-limit",
    "x-quota-used",
    "x-quota-remaining",
  ]) {
    const val = upstream.headers.get(h);
    if (val) outHeaders.set(h, val);
  }

  if (!upstream.ok || !upstream.body) {
    const contentType = upstream.headers.get("content-type") ?? "application/json";
    outHeaders.set("Content-Type", contentType);
    const text = await upstream.text();
    return new Response(text, { status: upstream.status, headers: outHeaders });
  }

  outHeaders.set("Content-Type", "text/event-stream; charset=utf-8");
  outHeaders.set("Cache-Control", "no-cache, no-transform");
  outHeaders.set("X-Accel-Buffering", "no");
  outHeaders.set("Connection", "keep-alive");

  return new Response(upstream.body, {
    status: upstream.status,
    headers: outHeaders,
  });
}
