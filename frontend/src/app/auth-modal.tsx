"use client";

import { FormEvent, useEffect, useState } from "react";

import { COPY, Lang } from "./i18n";
import { CheckIcon, CloseIcon, EyeIcon, EyeOffIcon } from "../components/icons";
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
 *  in JS or localStorage). Supports sign-up, sign-in, password reset and the post-signup
 *  email-confirmation view with resend; the parent learns about the session through
 *  `supabase.auth.onAuthStateChange`. */
export function AuthModal({ lang, open, mode, onClose, onModeChange }: AuthModalProps) {
  const t = COPY[lang].account;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [resending, setResending] = useState(false);
  // Set after a sign-up that requires email confirmation: the dialog then shows the
  // confirmation view (target email highlighted + resend button) instead of the form.
  const [pendingEmail, setPendingEmail] = useState<string | null>(null);

  // Reset stale state when the dialog reopens or switches mode (render-phase state
  // adjustment — the React-endorsed alternative to resetting inside an effect).
  const [lastKey, setLastKey] = useState<string | null>(null);
  const key = open ? mode : null;
  if (key !== lastKey) {
    setLastKey(key);
    if (key !== null) {
      setError(null);
      setNotice(null);
      setPendingEmail(null);
      setShowPassword(false);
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
  const confirming = pendingEmail !== null;
  const emailValid = /.+@.+\..+/.test(email.trim());
  // The 12-character minimum applies to NEW passwords only (register); sign-in must accept
  // any existing password, whatever its length.
  const passwordMinMet = password.length >= 12;
  const passwordValid = mode === "register" ? passwordMinMet : password.length > 0;
  const canSubmit = emailValid && (isReset || passwordValid) && !busy;

  function mapAuthError(message: string): string {
    const lower = message.toLowerCase();
    if (lower.includes("invalid login credentials")) return t.authErrors.invalidCredentials;
    if (lower.includes("user already registered")) return t.authErrors.emailTaken;
    return t.authErrors.generic;
  }

  async function handleResend() {
    if (!pendingEmail || resending) return;
    setResending(true);
    setError(null);
    setNotice(null);
    try {
      const { error: resendError } = await createClient().auth.resend({
        type: "signup",
        email: pendingEmail,
      });
      if (resendError) {
        setError(mapAuthError(resendError.message));
      } else {
        setNotice(t.resendSent);
      }
    } catch {
      setError(t.authErrors.generic);
    } finally {
      setResending(false);
    }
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
          // Email confirmation required: switch to the confirmation view (with resend).
          setPendingEmail(cleanEmail);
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
    "pp-field w-full rounded-lg border border-black/[0.1] bg-white px-3 py-2 text-sm text-[#1F1F1F] outline-none focus:border-[#1A56DB] focus:ring-[3px] focus:ring-[#1A56DB]/15 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100";

  const title = isReset ? t.resetTitle : t.accountTitle;

  // Post-signup email-confirmation view: target email highlighted, resend button, spam note.
  if (confirming) {
    return (
      <div
        className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-[2px]"
        role="dialog"
        aria-modal="true"
        aria-label={t.confirmEmailTitle}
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
            <h2 className="text-sm font-semibold text-[#1F1F1F] dark:text-zinc-50">
              {t.confirmEmailTitle}
            </h2>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close"
              className="rounded-lg p-1.5 text-[#5F6368] transition-colors hover:bg-black/[0.04] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
            >
              <CloseIcon className="h-4 w-4" />
            </button>
          </div>
          <p className="text-xs leading-relaxed text-[#5F6368] dark:text-zinc-400">
            {t.confirmEmailBody}{" "}
            <span className="break-all rounded bg-black/[0.04] px-1.5 py-0.5 font-medium text-[#1F1F1F] dark:bg-zinc-800 dark:text-zinc-100">
              {pendingEmail}
            </span>
          </p>
          <p className="text-[11px] leading-relaxed text-[#5F6368] dark:text-zinc-500">
            {t.checkSpam}
          </p>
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
            type="button"
            onClick={() => void handleResend()}
            disabled={resending}
            className="inline-flex h-10 items-center justify-center rounded-xl border border-[#1A56DB]/30 px-4 text-sm font-medium text-[#1A56DB] transition-colors hover:bg-[#1A56DB]/[0.06] disabled:cursor-not-allowed disabled:opacity-50 dark:border-[#8AB4F8]/40 dark:text-[#8AB4F8] dark:hover:bg-[#8AB4F8]/10"
          >
            {resending ? "…" : t.resendEmail}
          </button>
          <button
            type="button"
            onClick={() => {
              setPendingEmail(null);
              onModeChange("login");
            }}
            className="self-center text-xs font-medium text-[#1A56DB] transition-colors hover:text-[#1E40AF] dark:text-[#8AB4F8] dark:hover:text-[#AECBFA]"
          >
            {t.backToSignIn}
          </button>
        </div>
      </div>
    );
  }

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
            <CloseIcon className="h-4 w-4" />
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

        {/* What the free account includes — shown on the register tab only */}
        {mode === "register" && (
          <div className="flex flex-col gap-1.5 rounded-xl border border-black/[0.06] bg-black/[0.02] p-3 dark:border-zinc-800 dark:bg-zinc-950/60">
            <span className="text-[11px] font-semibold text-[#5F6368] dark:text-zinc-400">
              {t.includesTitle}
            </span>
            <ul className="flex flex-col gap-1">
              {t.includes.map((point) => (
                <li
                  key={point}
                  className="flex items-start gap-1.5 text-[11px] leading-snug text-[#1F1F1F] dark:text-zinc-300"
                >
                  <CheckIcon className="mt-0.5 h-3 w-3 shrink-0 text-emerald-600 dark:text-emerald-400" />
                  <span>{point}</span>
                </li>
              ))}
            </ul>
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
                <span className="relative block">
                  <input
                    type={showPassword ? "text" : "password"}
                    autoComplete={mode === "register" ? "new-password" : "current-password"}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                    minLength={mode === "register" ? 12 : undefined}
                    className={`${inputClass} pr-9`}
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    aria-label={showPassword ? t.hidePassword : t.showPassword}
                    title={showPassword ? t.hidePassword : t.showPassword}
                    className="absolute top-1/2 right-1.5 -translate-y-1/2 rounded-md p-1 text-[#5F6368] transition-colors hover:bg-black/[0.04] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
                  >
                    {showPassword ? (
                      <EyeOffIcon className="h-4 w-4" />
                    ) : (
                      <EyeIcon className="h-4 w-4" />
                    )}
                  </button>
                </span>
              </label>
              {mode === "register" && (
                <p
                  className={`flex items-center gap-1 text-[11px] ${
                    passwordMinMet
                      ? "font-medium text-emerald-600 dark:text-emerald-400"
                      : "text-[#5F6368] dark:text-zinc-500"
                  }`}
                >
                  <CheckIcon className="h-3 w-3" />
                  {t.passwordMinLabel}
                  {passwordMinMet ? ` · ${t.passwordMinMet}` : ""}
                </p>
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
