/**
 * Scheme allowlist for backend-provided urls rendered as links. Only http(s) urls and
 * in-page "#..." anchors pass; javascript:, data:, vbscript: and other schemes, or
 * input that does not parse as an absolute url, return null so callers render a
 * non-link fallback instead of an injectable href.
 */
export function safeHref(url: string | null | undefined): string | null {
  if (!url) return null;
  if (url.startsWith("#")) return url;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}
