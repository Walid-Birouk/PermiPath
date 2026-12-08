import { NextResponse } from "next/server";

function backendEndpoint(path: string): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL(path, base.endsWith("/") ? base : `${base}/`);
}

/** Server-side proxy for the backend model catalog (`GET /models`): the frontend reads
 *  the default answer model and the EU/CN region badges from here instead of hardcoding
 *  them. No client-supplied x-forwarded-for is forwarded (client XFF is spoofable). */
export async function GET() {
  let upstream: Response;
  try {
    upstream = await fetch(backendEndpoint("models"), {
      cache: "no-store",
      signal: AbortSignal.timeout(5_000),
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
