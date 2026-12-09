/**
 * Validated Supabase env configuration, shared by the proxy, the server client, the browser
 * client and the route-handler guards.
 *
 * supabase-js validates the URL at client-construction time and THROWS
 * ("Invalid supabaseUrl: Must be a valid HTTP or HTTPS URL.") when the value is not an
 * absolute http(s) URL — a missing `https://` prefix is the classic paste mistake. An
 * unguarded throw in the Next.js proxy would 500 every page and API route on the deployment
 * (static assets stay up because the proxy matcher excludes them), so every consumer goes
 * through this helper: missing OR malformed configuration means "not configured" (anonymous
 * mode), never an exception.
 */
export interface SupabaseConfig {
  url: string;
  key: string;
}

/** The Supabase env config when both vars are set and the URL is a valid http(s) URL, else null. */
export function supabaseConfig(): SupabaseConfig | null {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
  if (!url || !key) return null;
  // Same check supabase-js applies in its constructor (protocol + URL parse).
  if (!/^https?:\/\//i.test(url)) return null;
  try {
    new URL(url);
  } catch {
    return null;
  }
  return { url, key };
}
