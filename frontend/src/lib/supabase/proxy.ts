import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";

import { supabaseConfig } from "./config";

/** Session refresh for the Next.js 16 proxy (src/proxy.ts): reads the auth cookies from the
 * request, lets Supabase refresh expired tokens, and writes the updated cookies back onto
 * the response. When the Supabase env vars are unset or malformed (local dev without a
 * project, or a bad value on the host), the request passes through untouched and every
 * visitor stays anonymous — supabase-js throws on a non-http(s) URL, and an unguarded throw
 * here would 500 every page and API route, so the config goes through supabaseConfig(). */
export async function updateSession(request: NextRequest) {
  let supabaseResponse = NextResponse.next({ request });

  const config = supabaseConfig();
  if (!config) {
    if (process.env.NEXT_PUBLIC_SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY) {
      console.error(
        "Supabase env vars are set but NEXT_PUBLIC_SUPABASE_URL is not a valid http(s) URL; continuing anonymously.",
      );
    }
    return supabaseResponse;
  }

  const supabase = createServerClient(config.url, config.key, {
    cookies: {
      getAll() {
        return request.cookies.getAll();
      },
      setAll(cookiesToSet) {
        for (const { name, value } of cookiesToSet) {
          request.cookies.set(name, value);
        }
        supabaseResponse = NextResponse.next({ request });
        for (const { name, value, options } of cookiesToSet) {
          supabaseResponse.cookies.set(name, value, options);
        }
      },
    },
  });

  // IMPORTANT: do not run code between createServerClient and getUser(); it must be a
  // straight call so Supabase can reliably refresh the session cookie.
  await supabase.auth.getUser();

  return supabaseResponse;
}
