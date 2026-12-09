import { proxyBackend } from "@/app/api/_backend";

export async function GET() {
  return proxyBackend("usage", { timeoutMs: 5_000 });
}
