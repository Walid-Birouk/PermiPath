import { NextRequest, NextResponse } from "next/server";
import { proxyBackend } from "@/app/api/_backend";

export async function GET(
  _request: NextRequest,
  context: { params: Promise<{ code: string }> },
) {
  const { code } = await context.params;
  const trimmed = code.trim();
  if (!/^(?:[0-9]{5}|2[ABab][0-9]{3})$/.test(trimmed)) {
    return NextResponse.json({ detail: "invalid_commune_code" }, { status: 422 });
  }

  return proxyBackend(`locations/${encodeURIComponent(trimmed)}/office`, { timeoutMs: 5_000 });
}
