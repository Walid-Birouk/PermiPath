"use client";

import { FormEvent, useEffect, useState } from "react";

import { COPY, Lang } from "./i18n";
import { createClient } from "../lib/supabase/client";

export type AuthMode = "register" | "login" | "reset";

interface AuthModalProps {
  lang: Lang;
  open: boolean;
  mode: AuthMode;
  onClose: () => void;
  onModeChange: (mode: AuthMode) => void;
}

/** Supabase Auth dialog (cookie-based SSR session via @supabase/ssr — no token is handled
 *  in JS or localStorage). Supports sign-up, sign-in and password reset; the parent learns
 *  about the session through `supabase.auth.onAuthStateChange`. */
export function AuthModal({ lang, open, mode, onClose, onModeChange }: AuthModalProps) {
  const t = COPY[lang].account;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Reset stale error/notice when the dialog reopens or switches mode (render-phase state
  // adjustment — the React-endorsed alternative to resetting inside an effect).
  const [lastKey, setLastKey] = useState<string | null>(null);
  const key = open ? mode : null;
  if (key !== lastKey) {
    setLastKey(key);
    if (key !== null) {
      setError(null);
      setNotice(null);
    }
  }

  // Esc closes the dialog, like the other overlays.
  useEffect(() => {
    if (!open) return;
    function onKeyDown(e: globalThis.KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const isReset = mode === "reset";
  const emailValid = /.+@.+\..+/.test(email.trim());
  // The 12-character minimum applies to NEW passwords only (register); sign-in must accept
  // any existing password, whatever its length.
  const passwordValid = mode === "register" ? password.length >= 12 : password.length > 0;
  const canSubmit = emailValid && (isReset || passwordValid) && !busy;

  function mapAuthError(message: string): string {
    const lower = message.toLowerCase();
    if (lower.includes("invalid login credentials")) return t.authErrors.invalidCredentials;
    if (lower.includes("user already registered")) return t.authErrors.emailTaken;
    return t.authErrors.generic;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmit) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const supabase = createClient();
      const cleanEmail = email.trim();
      if (isReset) {
        const { error: resetError } = await supabase.auth.resetPasswordForEmail(cleanEmail, {
          redirectTo: window.location.origin,
        });
        if (resetError) {
          setError(mapAuthError(resetError.message));
        } else {
          setNotice(t.resetSent);
        }
      } else if (mode === "register") {
        const { data, error: signUpError } = await supabase.auth.signUp({
          email: cleanEmail,
          password,
        });
        if (signUpError) {
          setError(mapAuthError(signUpError.message));
        } else if (data.session) {
          // Email confirmation disabled: the session is live immediately.
          setPassword("");
          onClose();
        } else {
          // Email confirmation required: ask the user to confirm before signing in.
          setNotice(t.confirmEmail);
        }
      } else {
        const { error: signInError } = await supabase.auth.signInWithPassword({
          email: cleanEmail,
          password,
        });
        if (signInError) {
          setError(mapAuthError(signInError.message));
        } else {
          setPassword("");
          onClose();
        }
      }
    } catch {
      setError(t.authErrors.generic);
    } finally {
      setBusy(false);
    }
  }

  const inputClass =
    "w-full rounded-lg border border-black/[0.1] bg-white px-3 py-2 text-sm text-[#1F1F1F] outline-none focus:border-[#1A56DB] focus:ring-[3px] focus:ring-[#1A56DB]/15 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100";

  const title = isReset ? t.resetTitle : t.accountTitle;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <button
        type="button"
        aria-label="Close"
        onClick={onClose}
        className="absolute inset-0 cursor-default"
        tabIndex={-1}
      />
      <div className="relative flex w-full max-w-sm flex-col gap-4 rounded-2xl border border-black/[0.07] bg-white p-5 shadow-xl dark:border-zinc-800 dark:bg-zinc-900">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[#1F1F1F] dark:text-zinc-50">{title}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-lg p-1.5 text-[#5F6368] transition-colors hover:bg-black/[0.04] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="h-4 w-4"
              aria-hidden="true"
            >
              <path d="M18 6 6 18" />
              <path d="m6 6 12 12" />
            </svg>
          </button>
        </div>

        {/* Register / sign-in mode toggle (hidden in reset mode) */}
        {!isReset && (
          <div
            className="grid grid-cols-2 rounded-xl border border-black/[0.07] bg-black/[0.02] p-1 dark:border-zinc-800 dark:bg-zinc-950/60"
            role="tablist"
          >
            {(["register", "login"] as AuthMode[]).map((m) => (
              <button
                key={m}
                type="button"
                role="tab"
                aria-selected={mode === m}
                onClick={() => onModeChange(m)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                  mode === m
                    ? "bg-white text-[#1F1F1F] shadow-sm dark:bg-zinc-800 dark:text-zinc-50"
                    : "text-[#5F6368] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:text-zinc-100"
                }`}
              >
                {m === "register" ? t.createAccount : t.signIn}
              </button>
            ))}
          </div>
        )}

        <form onSubmit={handleSubmit} className="flex flex-col gap-3">
          <label className="flex flex-col gap-1 text-xs font-medium text-[#5F6368] dark:text-zinc-400">
            {t.email}
            <input
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
              className={inputClass}
            />
          </label>
          {!isReset && (
            <>
              <label className="flex flex-col gap-1 text-xs font-medium text-[#5F6368] dark:text-zinc-400">
                {t.password}
                <input
                  type="password"
                  autoComplete={mode === "register" ? "new-password" : "current-password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  minLength={mode === "register" ? 12 : undefined}
                  className={inputClass}
                />
              </label>
              {mode === "register" && (
                <p className="text-[11px] text-[#5F6368] dark:text-zinc-500">{t.passwordHint}</p>
              )}
            </>
          )}
          {isReset && (
            <p className="text-[11px] text-[#5F6368] dark:text-zinc-500">{t.resetHint}</p>
          )}

          {error && (
            <p className="text-xs text-red-600 dark:text-red-400" role="alert">
              {error}
            </p>
          )}
          {notice && (
            <p className="text-xs text-[#1A56DB] dark:text-[#8AB4F8]" role="status">
              {notice}
            </p>
          )}

          <button
            type="submit"
            disabled={!canSubmit}
            className="mt-1 inline-flex h-10 items-center justify-center rounded-xl bg-[#1A56DB] px-4 text-sm font-medium text-white shadow-xs transition-all hover:bg-[#1E40AF] disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[#5F6368] dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600"
          >
            {busy ? "…" : isReset ? t.resetSubmit : t.authSubmit}
          </button>
        </form>

        {mode === "login" && (
          <button
            type="button"
            onClick={() => onModeChange("reset")}
            className="self-center text-xs font-medium text-[#1A56DB] transition-colors hover:text-[#1E40AF] dark:text-[#8AB4F8] dark:hover:text-[#AECBFA]"
          >
            {t.resetPassword}
          </button>
        )}
        {isReset && (
          <button
            type="button"
            onClick={() => onModeChange("login")}
            className="self-center text-xs font-medium text-[#1A56DB] transition-colors hover:text-[#1E40AF] dark:text-[#8AB4F8] dark:hover:text-[#AECBFA]"
          >
            {t.backToSignIn}
          </button>
        )}
      </div>
    </div>
  );
}
