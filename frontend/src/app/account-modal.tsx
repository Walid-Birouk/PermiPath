"use client";

import { FormEvent, useEffect, useState } from "react";

import { COPY, Lang } from "./i18n";
import {
  CheckIcon,
  ChevronDownIcon,
  CloseIcon,
  EyeIcon,
  EyeOffIcon,
  LockIcon,
  UserIcon,
  WarningTriangleIcon,
} from "../components/icons";
import { createClient } from "../lib/supabase/client";

/** Shape of the read-only quota reported by `GET /api/quota` (mirrors QuotaState in
 *  ask-client.tsx; structurally compatible). */
export interface AccountQuota {
  limit: number;
  used: number | null;
  remaining: number | null;
  tier?: "anonymous" | "account";
}

interface AccountModalProps {
  lang: Lang;
  open: boolean;
  email: string;
  quota: AccountQuota | null;
  onClose: () => void;
  onSignOut: () => void;
}

/** Self-service account dialog: account & daily quota, password change and the two-step
 *  account deletion (server-side `DELETE /api/account` with the service-role key, D-044).
 *  No token is handled in the browser; password updates go through the Supabase Auth
 *  client, which stores the session in SSR cookies. */
export function AccountModal({ lang, open, email, quota, onClose, onSignOut }: AccountModalProps) {
  const t = COPY[lang].account;
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  // The change-password form stays collapsed behind its toggle row until opened.
  const [pwOpen, setPwOpen] = useState(false);
  const [pwBusy, setPwBusy] = useState(false);
  const [pwError, setPwError] = useState<string | null>(null);
  const [pwNotice, setPwNotice] = useState<string | null>(null);
  // Deletion: null = unknown yet, then whether the server has SUPABASE_SERVICE_ROLE_KEY.
  const [deletionAvailable, setDeletionAvailable] = useState<boolean | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleteEmailInput, setDeleteEmailInput] = useState("");
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [deleted, setDeleted] = useState(false);

  // Reset the dialog state when it reopens (render-phase state adjustment, the
  // React-endorsed alternative to resetting inside an effect).
  const [lastOpen, setLastOpen] = useState(false);
  if (open !== lastOpen) {
    setLastOpen(open);
    if (open) {
      setNewPassword("");
      setConfirmPassword("");
      setShowPassword(false);
      setPwOpen(false);
      setPwError(null);
      setPwNotice(null);
      setConfirmingDelete(false);
      setDeleteEmailInput("");
      setDeleteError(null);
      setDeleted(false);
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

  // Learn whether this deployment can delete accounts (service-role key configured).
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    fetch("/api/account", { cache: "no-store" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled && data && typeof data.deletion_available === "boolean") {
          setDeletionAvailable(data.deletion_available);
        }
      })
      .catch(() => {
        // Leave it null: the delete button stays enabled but a 501 shows the note.
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  if (!open) return null;

  const passwordMinMet = newPassword.length >= 12;
  const passwordsMatch = newPassword === confirmPassword;
  const canChangePassword = passwordMinMet && passwordsMatch && !pwBusy;

  function closePasswordForm() {
    setPwOpen(false);
    setNewPassword("");
    setConfirmPassword("");
    setShowPassword(false);
    setPwError(null);
  }

  async function handleChangePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canChangePassword) return;
    setPwBusy(true);
    setPwError(null);
    setPwNotice(null);
    try {
      const { error } = await createClient().auth.updateUser({ password: newPassword });
      if (error) {
        setPwError(error.message);
      } else {
        setNewPassword("");
        setConfirmPassword("");
        setShowPassword(false);
        setPwOpen(false);
        setPwNotice(t.passwordUpdated);
      }
    } catch {
      setPwError(t.authErrors.generic);
    } finally {
      setPwBusy(false);
    }
  }

  async function handleDeleteAccount() {
    if (deleteBusy || deleteEmailInput.trim() !== email) return;
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      const res = await fetch("/api/account", { method: "DELETE" });
      if (res.status === 501) {
        setDeletionAvailable(false);
        setDeleteError(t.deleteNotConfigured);
        return;
      }
      if (!res.ok) {
        setDeleteError(t.deleteFailed);
        return;
      }
      setDeleted(true);
      onSignOut(); // clears the session cookies; the auth-state listener resets the UI
      window.setTimeout(() => onClose(), 1200);
    } catch {
      setDeleteError(t.deleteFailed);
    } finally {
      setDeleteBusy(false);
    }
  }

  const used = quota?.used ?? null;
  const usedPct = quota ? Math.min(100, Math.round(((used ?? 0) / quota.limit) * 100)) : 0;
  const inputClass =
    "pp-field w-full rounded-lg border border-black/[0.1] bg-white px-3 py-2 text-sm text-[#1F1F1F] outline-none focus:border-[#1A56DB] focus:ring-[3px] focus:ring-[#1A56DB]/15 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100";
  const sectionLabel =
    "text-[11px] font-semibold uppercase tracking-wider text-[#5F6368] dark:text-zinc-500";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label={t.accountModalTitle}
    >
      <button
        type="button"
        aria-label="Close"
        onClick={onClose}
        className="absolute inset-0 cursor-default"
        tabIndex={-1}
      />
      <div className="relative flex max-h-[85dvh] w-full max-w-md flex-col gap-5 overflow-y-auto rounded-2xl border border-black/[0.07] bg-white p-5 shadow-xl dark:border-zinc-800 dark:bg-zinc-900">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[#1F1F1F] dark:text-zinc-50">
            {t.accountModalTitle}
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

        {deleted ? (
          <p
            className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-xs font-medium text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/50 dark:text-emerald-300"
            role="status"
          >
            <CheckIcon className="h-4 w-4 shrink-0" />
            {t.deleteSuccess}
          </p>
        ) : (
          <>
            {/* Compte & quota */}
            <section className="flex flex-col gap-2.5" aria-label={t.accountSection}>
              <span className={sectionLabel}>{t.accountSection}</span>
              <div className="flex items-center justify-between gap-2">
                <span
                  title={email}
                  className="inline-flex min-w-0 items-center gap-1.5 rounded-full border border-black/[0.07] bg-white/80 px-2.5 py-1 text-[11px] text-[#1F1F1F] dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200"
                >
                  <UserIcon className="h-3 w-3 shrink-0" />
                  <span className="truncate">{email}</span>
                </span>
                {/* Tier badge: structured for future paid (Stripe) tiers. */}
                <span className="shrink-0 rounded-full bg-[#D3E3FD] px-2 py-0.5 text-[10px] font-semibold text-[#1E40AF] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]">
                  {t.tierFree}
                </span>
              </div>
              {quota ? (
                <div className="flex flex-col gap-1.5">
                  <div className="flex items-center justify-between text-[11px] text-[#5F6368] dark:text-zinc-400">
                    <span>{t.quotaUsed(used, quota.limit)}</span>
                    <span>{t.quotaReset}</span>
                  </div>
                  <div
                    className="h-1.5 w-full overflow-hidden rounded-full bg-black/[0.06] dark:bg-zinc-800"
                    role="progressbar"
                    aria-valuenow={used ?? 0}
                    aria-valuemin={0}
                    aria-valuemax={quota.limit}
                    aria-label={t.accountSection}
                  >
                    <div
                      className="h-full rounded-full bg-[#1A56DB] transition-all dark:bg-[#8AB4F8]"
                      style={{ width: `${usedPct}%` }}
                    />
                  </div>
                </div>
              ) : (
                <p className="text-[11px] text-[#5F6368] dark:text-zinc-500">{t.quotaUnknown}</p>
              )}
            </section>

            {/* Sécurité: change password, collapsed behind its toggle row until opened */}
            <section className="flex flex-col gap-2.5" aria-label={t.securitySection}>
              <span className={sectionLabel}>{t.securitySection}</span>
              {pwNotice && (
                <p className="text-xs text-emerald-600 dark:text-emerald-400" role="status">
                  {pwNotice}
                </p>
              )}
              <button
                type="button"
                onClick={() => {
                  setPwOpen((v) => !v);
                  setPwError(null);
                }}
                aria-expanded={pwOpen}
                className="inline-flex h-9 w-full items-center justify-between gap-2 rounded-xl border border-black/[0.07] bg-white/80 px-3 text-xs font-medium text-[#1F1F1F] transition-colors hover:bg-white dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
              >
                <span className="inline-flex items-center gap-1.5">
                  <LockIcon className="h-3.5 w-3.5 text-[#5F6368] dark:text-zinc-400" />
                  {t.changePasswordTitle}
                </span>
                <ChevronDownIcon
                  className={`h-4 w-4 text-[#5F6368] transition-transform dark:text-zinc-400 ${
                    pwOpen ? "rotate-180" : ""
                  }`}
                />
              </button>
              {pwOpen && (
              <form onSubmit={handleChangePassword} className="flex flex-col gap-2.5">
                <label className="flex flex-col gap-1 text-xs font-medium text-[#5F6368] dark:text-zinc-400">
                  {t.newPassword}
                  <span className="relative block">
                    <input
                      type={showPassword ? "text" : "password"}
                      autoComplete="new-password"
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                      required
                      minLength={12}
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
                <p
                  className={`flex items-center gap-1 text-[11px] ${
                    newPassword.length === 0
                      ? "text-[#5F6368] dark:text-zinc-500"
                      : passwordMinMet
                        ? "font-medium text-emerald-600 dark:text-emerald-400"
                        : "text-amber-600 dark:text-amber-400"
                  }`}
                >
                  <CheckIcon className="h-3 w-3" />
                  {t.passwordMinLabel}
                  {passwordMinMet ? ` · ${t.passwordMinMet}` : ""}
                </p>
                <label className="flex flex-col gap-1 text-xs font-medium text-[#5F6368] dark:text-zinc-400">
                  {t.confirmPassword}
                  <input
                    type={showPassword ? "text" : "password"}
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    required
                    minLength={12}
                    className={inputClass}
                  />
                </label>
                {confirmPassword.length > 0 && !passwordsMatch && (
                  <p className="text-[11px] text-amber-600 dark:text-amber-400" role="alert">
                    {t.passwordMismatch}
                  </p>
                )}
                {pwError && (
                  <p className="text-xs text-red-600 dark:text-red-400" role="alert">
                    {pwError}
                  </p>
                )}
                <div className="flex items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={closePasswordForm}
                    className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-[#5F6368] transition-colors hover:bg-black/[0.04] dark:text-zinc-400 dark:hover:bg-zinc-800"
                  >
                    {t.cancel}
                  </button>
                  <button
                    type="submit"
                    disabled={!canChangePassword}
                    className="inline-flex h-9 items-center justify-center rounded-xl border border-black/[0.07] bg-white/80 px-3 text-xs font-medium text-[#1F1F1F] transition-all hover:bg-white disabled:cursor-not-allowed disabled:opacity-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
                  >
                    {pwBusy ? "…" : t.updatePassword}
                  </button>
                </div>
              </form>
              )}
            </section>

            {/* Session & suppression */}
            <section className="flex flex-col gap-2.5" aria-label={t.sessionSection}>
              <span className={sectionLabel}>{t.sessionSection}</span>
              <button
                type="button"
                onClick={() => {
                  onSignOut();
                  onClose();
                }}
                className="inline-flex h-9 items-center justify-center rounded-xl border border-black/[0.07] bg-white/80 px-3 text-xs font-medium text-[#1F1F1F] transition-all hover:bg-white dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
              >
                {t.signOut}
              </button>

              <div
                className={
                  confirmingDelete
                    ? "flex flex-col gap-2.5 rounded-xl border border-red-200/80 bg-red-50/60 p-3 dark:border-red-900/50 dark:bg-red-950/25"
                    : "flex flex-col gap-2.5"
                }
              >
                {!confirmingDelete ? (
                  <>
                    <button
                      type="button"
                      disabled={deletionAvailable === false}
                      onClick={() => {
                        setConfirmingDelete(true);
                        setDeleteError(null);
                      }}
                      className="inline-flex h-9 items-center justify-center gap-1.5 rounded-xl border border-red-300 bg-white px-3 text-xs font-medium text-red-700 transition-colors hover:bg-red-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-red-800 dark:bg-red-950 dark:text-red-300 dark:hover:bg-red-900"
                    >
                      <WarningTriangleIcon className="h-3.5 w-3.5" />
                      {t.deleteAccount}
                    </button>
                    {deletionAvailable === false && (
                      <p className="text-[11px] leading-relaxed text-red-700/80 dark:text-red-300/80">
                        {t.deleteNotConfigured}
                      </p>
                    )}
                  </>
                ) : (
                  <>
                    <p className="text-[11px] leading-relaxed text-red-800 dark:text-red-200">
                      {t.deleteWarning}
                    </p>
                    <label className="flex flex-col gap-1 text-xs font-medium text-red-800 dark:text-red-200">
                      {t.deleteConfirmLabel}
                      <input
                        type="email"
                        autoComplete="off"
                        value={deleteEmailInput}
                        onChange={(e) => setDeleteEmailInput(e.target.value)}
                        placeholder={email}
                        className={`${inputClass} border-red-200 dark:border-red-900/70`}
                      />
                    </label>
                    {deleteEmailInput.length > 0 && deleteEmailInput.trim() !== email && (
                      <p className="text-[11px] text-red-600 dark:text-red-400" role="alert">
                        {t.emailMismatch}
                      </p>
                    )}
                    {deleteError && (
                      <p className="text-xs text-red-600 dark:text-red-400" role="alert">
                        {deleteError}
                      </p>
                    )}
                    <div className="flex items-center justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setConfirmingDelete(false);
                          setDeleteEmailInput("");
                          setDeleteError(null);
                        }}
                        className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-[#5F6368] transition-colors hover:bg-black/[0.04] dark:text-zinc-400 dark:hover:bg-zinc-800"
                      >
                        {t.deleteCancel}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDeleteAccount()}
                        disabled={deleteBusy || deleteEmailInput.trim() !== email}
                        className="rounded-lg bg-red-600 px-2.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-red-700 dark:hover:bg-red-600"
                      >
                        {deleteBusy ? "…" : t.deleteConfirmButton}
                      </button>
                    </div>
                  </>
                )}
              </div>
            </section>
          </>
        )}
      </div>
    </div>
  );
}
