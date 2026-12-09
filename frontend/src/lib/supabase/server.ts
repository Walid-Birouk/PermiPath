import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";

import { supabaseConfig } from "./config";

/** Server-side Supabase client for Route Handlers (App Router, Next.js 16): the session
 * lives in cookies (`getAll`), and token refreshes are written back with `setAll` — allowed
 * here because `cookies()` in a Route Handler may set outgoing cookies. Create a new client
 * per request; never share one across requests. Callers must check supabaseConfig() first:
 * with unset or malformed env vars there is no client (anonymous mode), and supabase-js
 * would throw on construction with an invalid URL. */
export async function createClient() {
  const config = supabaseConfig();
  if (!config) {
    throw new Error("Supabase is not configured (NEXT_PUBLIC_SUPABASE_URL / NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY missing or invalid).");
  }
  const cookieStore = await cookies();

  return createServerClient(config.url, config.key, {
      cookies: {
        getAll() {
          return cookieStore.getAll();
        },
        setAll(cookiesToSet) {
          try {
            for (const { name, value, options } of cookiesToSet) {
              cookieStore.set(name, value, options);
            }
          } catch {
            // Called from a context that cannot set cookies (e.g. a Server Component):
            // the proxy (src/proxy.ts) refreshes the session instead, so this is safe
            // to ignore here.
          }
        },
      },
    },
  );
}
