import { type NextRequest } from "next/server";

import { updateSession } from "@/lib/supabase/proxy";

/** Next.js 16 proxy (the renamed middleware): refreshes the Supabase Auth session cookies
 * on every page/API request so the server-side routes can read the session. */
export async function proxy(request: NextRequest) {
  return await updateSession(request);
}

export const config = {
  matcher: [
    /*
     * Run on everything except static assets, image optimization and the favicon/icons —
     * a proxy without a matcher would also run on those and could block them.
     */
    "/((?!_next/static|_next/image|favicon.ico|icon.svg|.*\\.(?:svg|png|jpg|jpeg|gif|webp)$).*)",
  ],
};
