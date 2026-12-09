import { createBrowserClient } from "@supabase/ssr";

import { supabaseConfig } from "./config";

/** Browser Supabase client (cookie-based session via @supabase/ssr). Singleton per page:
 * `createBrowserClient` is cheap and shares the cookie storage, so one instance is reused.
 * Only call when supabaseConfig() is non-null (the UI gates on the same check): supabase-js
 * throws at construction when the URL is not a valid http(s) URL. */
export function createClient() {
  const config = supabaseConfig();
  if (!config) {
    throw new Error("Supabase is not configured (NEXT_PUBLIC_SUPABASE_URL / NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY missing or invalid).");
  }
  return createBrowserClient(config.url, config.key);
}
