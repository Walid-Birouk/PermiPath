import { NextRequest, NextResponse } from "next/server";
import { backendEndpoint, proxyBackend } from "@/app/api/_backend";

export async function GET(request: NextRequest) {
  const q = request.nextUrl.searchParams.get("q")?.trim() ?? "";
  if (q.length < 2 || q.length > 80) {
    return NextResponse.json([], { status: 200 });
  }

  const target = backendEndpoint("locations");
  target.searchParams.set("q", q);

  // Any upstream failure (unreachable, non-ok, unparsable) degrades to an empty list.
  return proxyBackend(target, {
    timeoutMs: 4_000,
    fallback: NextResponse.json([], { status: 200 }),
  });
}
