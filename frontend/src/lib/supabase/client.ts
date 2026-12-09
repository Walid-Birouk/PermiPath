import { createBrowserClient } from "@supabase/ssr";

/** Browser Supabase client (cookie-based session via @supabase/ssr). Singleton per page:
 * `createBrowserClient` is cheap and shares the cookie storage, so one instance is reused. */
export function createClient() {
  return createBrowserClient(
    process.env.NEXT_PUBLIC_SUPABASE_URL!,
    process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY!,
  );
}
