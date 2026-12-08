import { NextRequest, NextResponse } from "next/server";

function backendEndpoint(path: string): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL(path, base.endsWith("/") ? base : `${base}/`);
}

export async function GET(
  _request: NextRequest,
  context: { params: Promise<{ code: string }> },
) {
  const { code } = await context.params;
  const trimmed = code.trim();
  if (!/^(?:[0-9]{5}|2[ABab][0-9]{3})$/.test(trimmed)) {
    return NextResponse.json({ detail: "invalid_commune_code" }, { status: 422 });
  }

  try {
    const upstream = await fetch(
      backendEndpoint(`locations/${encodeURIComponent(trimmed)}/office`),
      {
        cache: "no-store",
        signal: AbortSignal.timeout(5_000),
      },
    );
    const text = await upstream.text();
    try {
      const data: unknown = JSON.parse(text);
      return NextResponse.json(data, { status: upstream.status });
    } catch {
      return NextResponse.json({ detail: "invalid_upstream_response" }, { status: 502 });
    }
  } catch {
    return NextResponse.json({ detail: "backend_unreachable" }, { status: 502 });
  }
}
