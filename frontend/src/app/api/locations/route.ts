import { NextRequest, NextResponse } from "next/server";

function backendEndpoint(path: string): URL {
  const base = process.env.BACKEND_URL ?? process.env.API_URL ?? "http://localhost:8000";
  return new URL(path, base.endsWith("/") ? base : `${base}/`);
}

export async function GET(request: NextRequest) {
  const q = request.nextUrl.searchParams.get("q")?.trim() ?? "";
  if (q.length < 2 || q.length > 80) {
    return NextResponse.json([], { status: 200 });
  }

  const target = backendEndpoint("locations");
  target.searchParams.set("q", q);

  try {
    const upstream = await fetch(target, {
      cache: "no-store",
      signal: AbortSignal.timeout(4_000),
    });
    if (!upstream.ok) {
      return NextResponse.json([], { status: 200 });
    }
    const data: unknown = await upstream.json();
    return NextResponse.json(data, { status: 200 });
  } catch {
    return NextResponse.json([], { status: 200 });
  }
}
