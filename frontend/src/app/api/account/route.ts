import { NextResponse } from "next/server";
import { createClient as createAdminClient } from "@supabase/supabase-js";

import { createClient } from "@/lib/supabase/server";

/**
 * Self-service account management (server-side only, D-044):
 *
 * - `GET /api/account` reports whether account deletion is available on this deployment.
 * - `DELETE /api/account` deletes the signed-in user's Supabase Auth account through the
 *   admin API and clears the session cookies.
 *
 * The admin call needs the SECRET `SUPABASE_SERVICE_ROLE_KEY`, which is read here on the
 * server only and must never be a `NEXT_PUBLIC_*` variable (AGENTS.md rule 8): the browser
 * only ever sees the publishable key. Without the service-role key, deletion is disabled
 * and `DELETE` answers 501, which the UI renders as a disabled button with a note.
 */

export async function GET() {
  const deletionAvailable = Boolean(
    process.env.NEXT_PUBLIC_SUPABASE_URL &&
      process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY &&
      process.env.SUPABASE_SERVICE_ROLE_KEY,
  );
  return NextResponse.json({ deletion_available: deletionAvailable });
}

export async function DELETE() {
  if (!process.env.NEXT_PUBLIC_SUPABASE_URL || !process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY) {
    return NextResponse.json({ detail: "auth_not_configured" }, { status: 401 });
  }
  // Verify the caller from the SSR session cookies (same seam as the /api/ask proxy).
  const supabase = await createClient();
  const {
    data: { user },
    error: userError,
  } = await supabase.auth.getUser();
  if (userError || !user) {
    return NextResponse.json({ detail: "unauthorized" }, { status: 401 });
  }
  const serviceRoleKey = process.env.SUPABASE_SERVICE_ROLE_KEY;
  if (!serviceRoleKey) {
    return NextResponse.json({ detail: "account_deletion_not_configured" }, { status: 501 });
  }
  const admin = createAdminClient(process.env.NEXT_PUBLIC_SUPABASE_URL, serviceRoleKey, {
    auth: { autoRefreshToken: false, persistSession: false },
  });
  const { error: deleteError } = await admin.auth.admin.deleteUser(user.id);
  if (deleteError) {
    return NextResponse.json({ detail: "deletion_failed" }, { status: 502 });
  }
  // Clear the local session cookies so the UI drops back to the anonymous state.
  await supabase.auth.signOut();
  return NextResponse.json({ ok: true });
}
