import { NextRequest } from "next/server";

/**
 * Client-IP forwarding headers for the Next.js API proxies (D-020).
 *
 * Trust model: client-supplied x-forwarded-for entries are spoofable and are
 * NEVER forwarded verbatim. In production the platform edge (Render) appends
 * the real client IP as the RIGHTMOST entry of the inbound x-forwarded-for,
 * so we extract only that rightmost non-empty entry and forward it.
 *
 * The backend applies client-IP-based per-visitor limits (/ask, /check) and trusts the
 * forwarded value only under a shared secret:
 *
 * - `FORWARD_CLIENT_IP="true"` (deployed frontend only; requires the platform
 *   edge to append the client IP). Locally the env stays unset and NOTHING is
 *   forwarded — the backend sees only the proxy peer IP.
 * - `INTERNAL_PROXY_SECRET` (optional): when set on both sides, it is sent as
 *   `X-Proxy-Secret`, and the backend honours `X-Client-IP` only when the
 *   secret matches its own value via hmac.compare_digest. Without the shared
 *   secret, X-Client-IP is untrusted noise.
 * - `X-Client-IP`: the rightmost non-empty inbound XFF entry, sent only when
 *   FORWARD_CLIENT_IP=true and a client IP was found.
 * - `X-Forwarded-For`: the same single entry, as a fallback for a backend
 *   deployment without INTERNAL_PROXY_SECRET configured (it reads the
 *   rightmost XFF entry, which here is the one entry we forwarded).
 *
 * This puts each visitor back in their own quota bucket instead of one shared
 * proxy-IP bucket, without ever letting clients spoof someone else's bucket.
 */
export function forwardedClientIpHeaders(request: NextRequest): Record<string, string> {
  const headers: Record<string, string> = {};
  if (process.env.FORWARD_CLIENT_IP !== "true") {
    return headers;
  }

  const proxySecret = process.env.INTERNAL_PROXY_SECRET;
  if (proxySecret) {
    headers["X-Proxy-Secret"] = proxySecret;
  }

  // Rightmost non-empty entry only: client-supplied left entries are dropped.
  const inboundXff = request.headers.get("x-forwarded-for");
  const clientIp = inboundXff
    ?.split(",")
    .map((entry) => entry.trim())
    .filter(Boolean)
    .pop();
  if (clientIp) {
    headers["X-Client-IP"] = clientIp;
    headers["X-Forwarded-For"] = clientIp;
  }
  return headers;
}
