import { NextRequest, NextResponse } from "next/server";

function backendEndpoint(path: string): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL(path, base.endsWith("/") ? base : `${base}/`);
}

export async function POST(request: NextRequest) {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "invalid_json" }, { status: 400 });
  }

  // No client-supplied x-forwarded-for is forwarded: the backend must only see the
  // proxy peer IP or the platform-injected XFF (client XFF entries are spoofable).
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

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
