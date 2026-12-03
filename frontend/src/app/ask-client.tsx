"use client";

import Link from "next/link";
import { FormEvent, KeyboardEvent, ReactNode, useEffect, useRef, useState } from "react";

import {
  AskResponse,
  CommuneOption,
  COPY,
  formatRetryAfter,
  JourneyStage,
  Lang,
  LocalOffice,
  ModelId,
  Nationality,
  StarterExample,
} from "./i18n";
import { LocationPicker } from "./location-picker";
import { ThemeToggle } from "./theme-toggle";
import { ThreadTurn, TurnCard } from "./turn-card";

const STAGES: JourneyStage[] = [
  "arriving",
  "renewing",
  "working",
  "finishing",
  "job_offer",
  "settling",
];

const NATIONALITIES: Nationality[] = ["unknown", "other", "algerian"];
const MODELS: ModelId[] = ["mistral-medium-2604", "deepseek-v4-1-flash-1017"];

interface Thread {
  id: string;
  title: string;
  nationality: Nationality;
  stage: JourneyStage | "";
  location: CommuneOption | null;
  turns: ThreadTurn[];
}

function makeId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

interface AskClientProps {
  statusSlot: ReactNode;
}

export function AskClient({ statusSlot }: AskClientProps) {
  const [lang, setLang] = useState<Lang>("fr");
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [nationality, setNationality] = useState<Nationality>("unknown");
  const [stage, setStage] = useState<JourneyStage | "">("");
  const [location, setLocation] = useState<CommuneOption | null>(null);
  const [model, setModel] = useState<ModelId>("mistral-medium-2604");
  const [checksOpen, setChecksOpen] = useState(false);
  const [salaryGross, setSalaryGross] = useState("");
  const [salaryPeriod, setSalaryPeriod] = useState<"annual" | "monthly">("annual");
  const [salaryCadre, setSalaryCadre] = useState(false);
  const [employerQuery, setEmployerQuery] = useState("");
  const [diplomaQuery, setDiplomaQuery] = useState("");
  const [romeCode, setRomeCode] = useState("");
  const [regionCode, setRegionCode] = useState("");
  const [inputError, setInputError] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [loadingOfficeTurnId, setLoadingOfficeTurnId] = useState<string | null>(null);

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const locationTriggerRef = useRef<HTMLButtonElement | null>(null);
  const threadEndRef = useRef<HTMLDivElement | null>(null);

  const t = COPY[lang];
  const activeThread = threads.find((th) => th.id === activeThreadId) ?? null;
  const activeTurnCount = activeThread?.turns.length ?? 0;
  const isBusy = activeThread?.turns.some((turn) => turn.status === "loading") ?? false;
  const trimmedLength = question.trim().length;
  const parsedSalary = Number.parseFloat(salaryGross.replace(",", "."));
  const hasSalary = Number.isFinite(parsedSalary) && parsedSalary > 0;
  const activeChecksCount =
    (hasSalary ? 1 : 0) +
    (employerQuery.trim().length >= 2 ? 1 : 0) +
    (diplomaQuery.trim().length >= 2 ? 1 : 0) +
    (romeCode.trim().length === 5 ? 1 : 0);

  function clearChecks() {
    setSalaryGross("");
    setSalaryCadre(false);
    setEmployerQuery("");
    setDiplomaQuery("");
    setRomeCode("");
    setRegionCode("");
  }

  useEffect(() => {
    function onGlobalKeyDown(e: globalThis.KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setActiveThreadId(null);
        setQuestion("");
        setInputError(null);
        setSidebarOpen(false);
        window.setTimeout(() => {
          textareaRef.current?.focus();
        }, 20);
      }
    }
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, []);

  useEffect(() => {
    if (activeTurnCount > 0) {
      threadEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
    }
  }, [activeTurnCount]);

  function autoResize(el: HTMLTextAreaElement | null) {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }

  function startNewThread() {
    setActiveThreadId(null);
    setQuestion("");
    setInputError(null);
    setSidebarOpen(false);
    window.setTimeout(() => {
      textareaRef.current?.focus();
      autoResize(textareaRef.current);
    }, 20);
  }

  function selectThread(thread: Thread) {
    setActiveThreadId(thread.id);
    setNationality(thread.nationality);
    setStage(thread.stage);
    setLocation(thread.location);
    setInputError(null);
    setSidebarOpen(false);
  }

  function deleteThread(threadId: string) {
    setThreads((prev) => prev.filter((th) => th.id !== threadId));
    if (activeThreadId === threadId) {
      setActiveThreadId(null);
    }
  }

  async function runTurn(
    rawQuestion: string,
    nat: Nationality,
    stg: JourneyStage | "",
    currentLang: Lang,
    targetThreadId: string | null,
    replaceTurnId?: string,
    loc: CommuneOption | null = location,
  ) {
    const cleaned = rawQuestion.trim();
    const copy = COPY[currentLang];
    if (cleaned.length < 5 || cleaned.length > 1000) {
      setInputError(copy.errors.tooShort);
      return;
    }

    setInputError(null);
    const turnId = replaceTurnId ?? makeId();
    const threadId = targetThreadId ?? makeId();

    const existingThread = targetThreadId
      ? threads.find((th) => th.id === targetThreadId)
      : undefined;

    const priorTurns = existingThread
      ? existingThread.turns.filter(
          (turn) =>
            turn.id !== replaceTurnId &&
            turn.status === "done" &&
            turn.response &&
            turn.response.kind === "answer",
        )
      : [];

    const history = priorTurns.slice(-6).map((turn) => ({
      question: turn.question,
      answer: turn.response!.sentences.map((s) => s.text).join(" ").slice(0, 1800),
    }));

    const pendingTurn: ThreadTurn = {
      id: turnId,
      question: cleaned,
      nationality: nat,
      stage: stg,
      location: loc,
      lang: currentLang,
      status: "loading",
    };

    if (existingThread) {
      setThreads((prev) =>
        prev.map((th) => {
          if (th.id !== threadId) return th;
          const nextTurns = replaceTurnId
            ? th.turns.map((turn) => (turn.id === replaceTurnId ? pendingTurn : turn))
            : [...th.turns, pendingTurn];
          return { ...th, nationality: nat, stage: stg, location: loc, turns: nextTurns };
        }),
      );
    } else {
      const newThread: Thread = {
        id: threadId,
        title: cleaned.length > 56 ? `${cleaned.slice(0, 56)}…` : cleaned,
        nationality: nat,
        stage: stg,
        location: loc,
        turns: [pendingTurn],
      };
      setThreads((prev) => [newThread, ...prev]);
      setActiveThreadId(threadId);
    }

    setQuestion("");
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }

    function updateTurn(patch: Partial<ThreadTurn>) {
      setThreads((prev) =>
        prev.map((th) =>
          th.id !== threadId
            ? th
            : {
                ...th,
                turns: th.turns.map((turn) =>
                  turn.id === turnId ? { ...turn, ...patch } : turn,
                ),
              },
        ),
      );
    }

    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: cleaned,
          fallback_lang: currentLang,
          nationality: nat,
          model,
          ...(loc ? { commune_code: loc.code } : {}),
          ...(stg ? { stage: stg } : {}),
          ...(history.length > 0 ? { history } : {}),
          ...(hasSalary
            ? {
                salary_gross: parsedSalary,
                salary_period: salaryPeriod,
                salary_cadre: salaryCadre,
              }
            : {}),
          ...(employerQuery.trim().length >= 2 ? { employer_query: employerQuery.trim() } : {}),
          ...(diplomaQuery.trim().length >= 2 ? { diploma_query: diplomaQuery.trim() } : {}),
          ...(romeCode.trim().length === 5
            ? {
                rome_code: romeCode.trim().toUpperCase(),
                ...(regionCode ? { region_code: regionCode } : {}),
              }
            : {}),
        }),
      });

      if (response.status === 429) {
        const hint = formatRetryAfter(response.headers.get("retry-after"), currentLang);
        updateTurn({ status: "error", error: copy.errors.rateLimited(hint) });
        return;
      }
      if (response.status === 503) {
        let detail = "";
        try {
          const body = (await response.json()) as { detail?: string };
          detail = body.detail ?? "";
        } catch {
          detail = "";
        }
        updateTurn({
          status: "error",
          error: detail === "spend_cap" ? copy.errors.spendCap : copy.errors.upstreamUnavailable,
        });
        return;
      }
      if (response.status === 422) {
        updateTurn({ status: "error", error: copy.errors.tooShort });
        return;
      }
      if (response.status === 502) {
        updateTurn({ status: "error", error: copy.errors.unreachable });
        return;
      }
      if (!response.ok) {
        updateTurn({ status: "error", error: copy.errors.generic });
        return;
      }

      const data = (await response.json()) as AskResponse;
      // Switch UI language to match the detected prompt language
      if (data.lang_detected !== false && data.lang !== lang) {
        setLang(data.lang);
      }
      // If the backend detected Algerian agreement governance, keep that context on the thread
      if (data.governing === "agreement" && nat === "unknown") {
        setNationality("algerian");
        setThreads((prev) =>
          prev.map((th) => (th.id === threadId ? { ...th, nationality: "algerian" } : th)),
        );
      }
      updateTurn({ status: "done", response: data, error: undefined });
    } catch {
      updateTurn({ status: "error", error: copy.errors.unreachable });
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isBusy) return;
    void runTurn(question, nationality, stage, lang, activeThreadId);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !isBusy) {
      event.preventDefault();
      if (trimmedLength >= 5) {
        void runTurn(question, nationality, stage, lang, activeThreadId);
      } else {
        setInputError(t.errors.tooShort);
      }
    }
  }

  function handlePickExample(example: StarterExample) {
    const nextNat = example.nationality ?? "unknown";
    const nextStage = example.stage ?? "";
    setNationality(nextNat);
    setStage(nextStage);
    void runTurn(example.question, nextNat, nextStage, lang, null);
  }

  function handleFollowUp(followUpQuestion: string) {
    if (isBusy || !activeThread) return;
    void runTurn(followUpQuestion, nationality, stage, lang, activeThread.id);
  }

  function handleRetry(turn: ThreadTurn) {
    if (isBusy || !activeThread) return;
    void runTurn(turn.question, turn.nationality, turn.stage, turn.lang, activeThread.id, turn.id);
  }

  async function handleLocationChange(commune: CommuneOption | null, targetTurnId?: string) {
    setLocation(commune);
    if (!activeThread) return;
    const threadId = activeThread.id;
    setThreads((prev) =>
      prev.map((th) => (th.id === threadId ? { ...th, location: commune } : th)),
    );
    if (!commune) return;

    const targetTurn =
      (targetTurnId
        ? activeThread.turns.find((turn) => turn.id === targetTurnId)
        : [...activeThread.turns]
            .reverse()
            .find((turn) => turn.status === "done" && turn.response)) ?? null;

    if (!targetTurn || targetTurn.status !== "done" || !targetTurn.response) return;

    setLoadingOfficeTurnId(targetTurn.id);
    try {
      const res = await fetch(
        `/api/locations/${encodeURIComponent(commune.code)}/office`,
        { cache: "no-store" },
      );
      if (!res.ok) return;
      const office = (await res.json()) as LocalOffice;
      setThreads((prev) =>
        prev.map((th) =>
          th.id !== threadId
            ? th
            : {
                ...th,
                turns: th.turns.map((turn) =>
                  turn.id !== targetTurn.id || !turn.response
                    ? turn
                    : {
                        ...turn,
                        location: commune,
                        response: {
                          ...turn.response,
                          local_office: office,
                          next_question: null,
                        },
                      },
                ),
              },
        ),
      );
    } catch {
      // Non-fatal: the city stays selected for future turns even if the instant lookup fails.
    } finally {
      setLoadingOfficeTurnId((prev) => (prev === targetTurn.id ? null : prev));
    }
  }

  function renderComposer(mode: "hero" | "docked") {
    const isHero = mode === "hero";
    return (
      <form
        onSubmit={handleSubmit}
        className={`flex flex-col rounded-2xl border bg-white transition-all focus-within:border-blue-500/70 focus-within:ring-2 focus-within:ring-blue-500/15 dark:bg-zinc-900/90 dark:focus-within:border-blue-400/70 ${
          isHero
            ? "border-slate-300 shadow-md shadow-slate-900/[0.04] dark:border-zinc-800 dark:shadow-black/30"
            : "border-slate-300 shadow-lg shadow-slate-900/[0.06] dark:border-zinc-700/80 dark:shadow-black/40"
        }`}
      >
        <div className="px-4 pt-3.5 pb-2">
          <textarea
            ref={textareaRef}
            rows={isHero ? 2 : 1}
            value={question}
            onChange={(e) => {
              setQuestion(e.target.value);
              if (inputError) setInputError(null);
              autoResize(e.target);
            }}
            onKeyDown={handleKeyDown}
            placeholder={isHero ? t.questionPlaceholder : t.followUpPlaceholder}
            disabled={isBusy}
            aria-label={isHero ? t.questionPlaceholder : t.followUpPlaceholder}
            className="max-h-[168px] w-full resize-none bg-transparent text-[15px] leading-relaxed text-slate-950 placeholder:text-slate-700 focus:outline-none disabled:opacity-60 dark:text-zinc-50 dark:placeholder:text-zinc-500"
          />
        </div>

        {inputError && (
          <p className="px-4 pb-1.5 text-xs text-red-600 dark:text-red-400" role="alert">
            {inputError}
          </p>
        )}

        {checksOpen && (
          <div className="border-t border-slate-200 bg-slate-50/70 px-3.5 py-3 text-xs dark:border-zinc-800/80 dark:bg-zinc-950/60">
            <div className="mb-2 flex items-center justify-between">
              <span className="font-medium text-slate-800 dark:text-zinc-200">
                {lang === "fr"
                  ? "Vérifications officielles optionnelles (sans stockage)"
                  : "Optional official checks (not stored)"}
              </span>
              {activeChecksCount > 0 && (
                <button
                  type="button"
                  onClick={clearChecks}
                  className="text-[11px] font-medium text-slate-600 hover:text-slate-900 dark:text-zinc-400 dark:hover:text-zinc-100"
                >
                  {lang === "fr" ? "Effacer" : "Clear"}
                </button>
              )}
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <div className="flex items-center gap-1.5">
                <input
                  type="number"
                  min={1}
                  step="any"
                  value={salaryGross}
                  disabled={isBusy}
                  onChange={(e) => setSalaryGross(e.target.value)}
                  placeholder={lang === "fr" ? "Salaire brut (€)" : "Gross salary (€)"}
                  aria-label={lang === "fr" ? "Salaire brut" : "Gross salary"}
                  className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
                />
                <select
                  value={salaryPeriod}
                  disabled={isBusy}
                  aria-label={lang === "fr" ? "Période de salaire" : "Salary period"}
                  onChange={(e) => setSalaryPeriod(e.target.value as "annual" | "monthly")}
                  className="rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900 focus:border-blue-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
                >
                  <option value="annual">{lang === "fr" ? "/an" : "/yr"}</option>
                  <option value="monthly">{lang === "fr" ? "/mois" : "/mo"}</option>
                </select>
                <label className="inline-flex shrink-0 items-center gap-1 text-[11px] text-slate-700 dark:text-zinc-300">
                  <input
                    type="checkbox"
                    checked={salaryCadre}
                    disabled={isBusy}
                    onChange={(e) => setSalaryCadre(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  Cadre
                </label>
              </div>
              <input
                type="text"
                value={employerQuery}
                disabled={isBusy}
                onChange={(e) => setEmployerQuery(e.target.value)}
                placeholder={
                  lang === "fr"
                    ? "Employeur (SIREN, SIRET ou nom)"
                    : "Employer (SIREN, SIRET, or name)"
                }
                aria-label={lang === "fr" ? "Employeur" : "Employer"}
                className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
              />
              <input
                type="text"
                value={diplomaQuery}
                disabled={isBusy}
                onChange={(e) => setDiplomaQuery(e.target.value)}
                placeholder={
                  lang === "fr"
                    ? "Diplôme ou code RNCP (ex. RNCP34091)"
                    : "Diploma or RNCP code (e.g. RNCP34091)"
                }
                aria-label={lang === "fr" ? "Diplôme ou RNCP" : "Diploma or RNCP"}
                className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
              />
              <div className="flex items-center gap-1.5">
                <input
                  type="text"
                  maxLength={5}
                  value={romeCode}
                  disabled={isBusy}
                  onChange={(e) => setRomeCode(e.target.value.toUpperCase())}
                  placeholder={lang === "fr" ? "Code ROME (ex. M1805)" : "ROME code (e.g. M1805)"}
                  aria-label={lang === "fr" ? "Code ROME" : "ROME code"}
                  className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-500 focus:border-blue-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
                />
                <select
                  value={regionCode}
                  disabled={isBusy}
                  aria-label={lang === "fr" ? "Région" : "Region"}
                  onChange={(e) => setRegionCode(e.target.value)}
                  className="max-w-[140px] rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-900 focus:border-blue-500 focus:outline-none dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100"
                >
                  <option value="">{lang === "fr" ? "Toutes régions" : "All regions"}</option>
                  <option value="11">Île-de-France</option>
                  <option value="84">Auvergne-Rhône-Alpes</option>
                  <option value="75">Nouvelle-Aquitaine</option>
                  <option value="76">Occitanie</option>
                  <option value="93">PACA</option>
                  <option value="32">Hauts-de-France</option>
                  <option value="44">Grand Est</option>
                  <option value="52">Pays de la Loire</option>
                  <option value="53">Bretagne</option>
                  <option value="28">Normandie</option>
                  <option value="24">Centre-Val de Loire</option>
                  <option value="27">Bourgogne-Franche-Comté</option>
                  <option value="94">Corse</option>
                </select>
              </div>
            </div>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 px-3 py-2.5 dark:border-zinc-800/80">
          <div className="flex flex-wrap items-center gap-1.5">
            {/* Nationality / Legal Regime Selector */}
            <label
              title={t.nationalityHint}
              className={`relative inline-flex items-center gap-1.5 rounded-lg border py-1 pr-6 pl-2.5 text-xs transition-colors focus-within:border-blue-500 ${
                nationality === "algerian"
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900/70 dark:bg-emerald-950/60 dark:text-emerald-300"
                  : "border-slate-300 bg-slate-50 text-slate-700 hover:bg-slate-100 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800"
              }`}
            >
              <span
                className={`text-[11px] font-normal select-none ${
                  nationality === "algerian"
                    ? "text-emerald-700/80 dark:text-emerald-300/80"
                    : "text-slate-700 dark:text-zinc-500"
                }`}
              >
                {t.nationalityLabel}
              </span>
              <select
                value={nationality}
                disabled={isBusy}
                aria-label={t.nationalityLabel}
                onChange={(e) => setNationality(e.target.value as Nationality)}
                className="cursor-pointer appearance-none bg-transparent font-medium focus:outline-none disabled:opacity-50"
              >
                {NATIONALITIES.map((nat) => (
                  <option
                    key={nat}
                    value={nat}
                    className="bg-white text-slate-900 dark:bg-zinc-900 dark:text-zinc-100"
                  >
                    {t.nationalityOptions[nat]}
                  </option>
                ))}
              </select>
              <span
                className="pointer-events-none absolute right-2 text-[10px] text-slate-700 dark:text-zinc-500"
                aria-hidden="true"
              >
                ▾
              </span>
            </label>

            {/* Compact Stage Selector */}
            <label className="relative inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-slate-50 py-1 pr-6 pl-2.5 text-xs text-slate-700 transition-colors hover:bg-slate-100 focus-within:border-blue-500 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800">
              <span className="text-[11px] font-normal text-slate-700 select-none dark:text-zinc-500">
                {t.stageLabel}
              </span>
              <select
                value={stage}
                disabled={isBusy}
                aria-label={t.stageLabel}
                onChange={(e) => setStage(e.target.value as JourneyStage | "")}
                className="cursor-pointer appearance-none bg-transparent font-medium focus:outline-none disabled:opacity-50"
              >
                <option value="" className="bg-white text-slate-900 dark:bg-zinc-900 dark:text-zinc-100">
                  {t.stageAny}
                </option>
                {STAGES.map((stg) => (
                  <option
                    key={stg}
                    value={stg}
                    className="bg-white text-slate-900 dark:bg-zinc-900 dark:text-zinc-100"
                  >
                    {t.stages[stg]}
                  </option>
                ))}
              </select>
              <span
                className="pointer-events-none absolute right-2 text-[10px] text-slate-700 dark:text-zinc-500"
                aria-hidden="true"
              >
                ▾
              </span>
            </label>

            {/* Compact City / Postal Code Picker */}
            <LocationPicker
              lang={lang}
              value={location}
              disabled={isBusy}
              onChange={(commune) => void handleLocationChange(commune)}
              triggerRef={locationTriggerRef}
            />

            {/* Optional Stage 4A Official Checks Toggle */}
            <button
              type="button"
              disabled={isBusy}
              onClick={() => setChecksOpen((v) => !v)}
              aria-expanded={checksOpen}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors disabled:opacity-50 ${
                checksOpen || activeChecksCount > 0
                  ? "border-indigo-300 bg-indigo-50 text-indigo-800 dark:border-indigo-800/70 dark:bg-indigo-950/60 dark:text-indigo-200"
                  : "border-slate-300 bg-slate-50 text-slate-700 hover:bg-slate-100 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800"
              }`}
            >
              <span>{lang === "fr" ? "Vérificateurs" : "Checks"}</span>
              {activeChecksCount > 0 && (
                <span className="rounded-full bg-indigo-600 px-1.5 py-0.2 text-[10px] font-semibold text-white dark:bg-indigo-500">
                  {activeChecksCount}
                </span>
              )}
            </button>

            {/* Compact Model Selector */}
            <label
              title={t.modelHint}
              className="relative inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-slate-50 py-1 pr-6 pl-2.5 text-xs text-slate-700 transition-colors hover:bg-slate-100 focus-within:border-blue-500 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              <span className="text-[11px] font-normal text-slate-700 select-none dark:text-zinc-500">
                {t.modelLabel}
              </span>
              <select
                value={model}
                disabled={isBusy}
                aria-label={t.modelLabel}
                onChange={(e) => setModel(e.target.value as ModelId)}
                className="cursor-pointer appearance-none bg-transparent font-medium focus:outline-none disabled:opacity-50"
              >
                {MODELS.map((m) => (
                  <option
                    key={m}
                    value={m}
                    className="bg-white text-slate-900 dark:bg-zinc-900 dark:text-zinc-100"
                  >
                    {t.modelOptions[m]}
                  </option>
                ))}
              </select>
              <span
                className="pointer-events-none absolute right-2 text-[10px] text-slate-700 dark:text-zinc-500"
                aria-hidden="true"
              >
                ▾
              </span>
            </label>
          </div>

          <div className="flex items-center gap-2.5">
            {trimmedLength > 800 && (
              <span
                className={`font-mono text-[11px] ${
                  trimmedLength > 1000
                    ? "text-red-600 dark:text-red-400"
                    : "text-slate-700 dark:text-zinc-500"
                }`}
              >
                {trimmedLength}/1000
              </span>
            )}
            <button
              type="submit"
              disabled={isBusy || trimmedLength < 5 || trimmedLength > 1000}
              aria-label={t.askButton}
              className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-blue-700 text-white shadow-xs transition-all hover:bg-blue-800 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-700 dark:bg-blue-600 dark:hover:bg-blue-500 dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600"
            >
              {isBusy ? (
                <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/40 border-t-white" />
              ) : (
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-4 w-4"
                  aria-hidden="true"
                >
                  <path d="m5 12 7-7 7 7" />
                  <path d="M12 19V5" />
                </svg>
              )}
            </button>
          </div>
        </div>
      </form>
    );
  }

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      {/* Mobile sidebar backdrop */}
      {sidebarOpen && (
        <button
          type="button"
          aria-label="Close sidebar"
          onClick={() => setSidebarOpen(false)}
          className="fixed inset-0 z-30 bg-black/40 backdrop-blur-[2px] md:hidden"
        />
      )}

      {/* Left Sidebar (Perplexity rail) */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-64 shrink-0 flex-col border-r border-slate-300/90 bg-white/95 backdrop-blur-md transition-transform duration-200 md:sticky md:top-0 md:h-screen md:translate-x-0 dark:border-zinc-800/80 dark:bg-zinc-950/95 ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex h-14 items-center justify-between px-4">
          <button
            type="button"
            onClick={startNewThread}
            className="flex items-center gap-2.5 text-left"
          >
            <span
              className="flex h-7 w-7 items-center justify-center rounded-lg bg-blue-700 text-xs font-bold text-white shadow-xs dark:bg-blue-600"
              aria-hidden="true"
            >
              P
            </span>
            <span className="text-[15px] font-semibold tracking-tight text-slate-950 dark:text-zinc-50">
              PermiPath
            </span>
          </button>
          <button
            type="button"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close menu"
            className="rounded-lg p-1.5 text-slate-700 hover:bg-slate-100 md:hidden dark:text-zinc-400 dark:hover:bg-zinc-800"
          >
            ✕
          </button>
        </div>

        <div className="px-3 pb-3">
          <button
            type="button"
            onClick={startNewThread}
            className="flex w-full items-center justify-between rounded-xl border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-800 transition-colors hover:border-blue-300 hover:bg-blue-50/50 hover:text-blue-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:border-blue-800 dark:hover:bg-blue-950/40 dark:hover:text-blue-300"
          >
            <span className="inline-flex items-center gap-2">
              <span className="text-sm leading-none" aria-hidden="true">
                +
              </span>
              {t.newThread}
            </span>
            <kbd className="hidden rounded border border-slate-300 bg-white px-1.5 py-0.5 font-mono text-[10px] text-slate-700 sm:inline dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-500">
              ⌘K
            </kbd>
          </button>
        </div>

        {/* Ephemeral Session Threads */}
        <div className="flex flex-1 flex-col gap-1.5 overflow-y-auto px-3 py-2">
          <div className="flex items-center justify-between px-1.5">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-700 dark:text-zinc-500">
              {t.sessionThreads}
            </span>
          </div>

          {threads.length === 0 ? (
            <p className="px-1.5 py-2 text-xs leading-relaxed text-slate-700 dark:text-zinc-500">
              {t.emptyThreads}
            </p>
          ) : (
            <ul className="flex flex-col gap-1">
              {threads.map((th) => {
                const isActive = th.id === activeThreadId;
                return (
                  <li key={th.id} className="group relative">
                    <button
                      type="button"
                      onClick={() => selectThread(th)}
                      className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-2 pr-7 text-left text-xs transition-colors ${
                        isActive
                          ? "bg-blue-50 font-medium text-blue-900 dark:bg-blue-950/60 dark:text-blue-200"
                          : "text-slate-700 hover:bg-slate-100 hover:text-slate-950 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
                      }`}
                    >
                      <span
                        className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                          th.nationality === "algerian"
                            ? "bg-emerald-500"
                            : isActive
                              ? "bg-blue-500"
                              : "bg-slate-300 dark:bg-zinc-700"
                        }`}
                        aria-hidden="true"
                      />
                      <span className="truncate">{th.title}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => deleteThread(th.id)}
                      aria-label={t.deleteThread}
                      title={t.deleteThread}
                      className="absolute top-1/2 right-1.5 -translate-y-1/2 rounded p-1 text-[11px] text-slate-700 opacity-0 transition-opacity hover:bg-slate-200/70 hover:text-slate-700 group-hover:opacity-100 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
                    >
                      ✕
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {/* Sidebar Footer */}
        <div className="flex flex-col gap-3 border-t border-slate-300/90 p-3 dark:border-zinc-800/80">
          <div className="flex items-center gap-1.5 rounded-lg bg-slate-200/70 px-2.5 py-1.5 text-[11px] text-slate-700 dark:bg-zinc-900 dark:text-zinc-400">
            <svg
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="h-3.5 w-3.5 shrink-0 text-slate-700"
              aria-hidden="true"
            >
              <rect width="18" height="11" x="3" y="11" rx="2" ry="2" />
              <path d="M7 11V7a5 5 0 0 1 10 0v4" />
            </svg>
            <span className="leading-snug">{t.sessionPrivacyHint}</span>
          </div>

          <div className="flex items-center justify-between gap-2">
            <Link
              href="/metrics"
              className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 hover:text-slate-950 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
            >
              <svg
                xmlns="http://www.w3.org/2000/svg"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                className="h-3.5 w-3.5"
                aria-hidden="true"
              >
                <path d="M3 3v18h18" />
                <path d="m19 9-5 5-4-4-3 3" />
              </svg>
              {lang === "fr" ? "Métriques" : "Metrics"}
            </Link>
            <div>{statusSlot}</div>
          </div>
        </div>
      </aside>

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Minimal Top Utility Bar */}
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-3 border-b border-slate-300/85 bg-background/85 px-4 backdrop-blur-md sm:px-6 dark:border-zinc-800/70">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              aria-label="Open menu"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-300 bg-white text-slate-700 hover:bg-slate-100 md:hidden dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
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
                <line x1="4" x2="20" y1="6" y2="6" />
                <line x1="4" x2="20" y1="12" y2="12" />
                <line x1="4" x2="20" y1="18" y2="18" />
              </svg>
            </button>
            {activeThread ? (
              <span className="truncate text-sm font-medium text-slate-700 dark:text-zinc-300">
                {activeThread.title}
              </span>
            ) : (
              <span className="rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[11px] font-medium text-blue-700 dark:border-blue-900/70 dark:bg-blue-950/60 dark:text-blue-300">
                Beta · Official RAG
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            {activeThread && (
              <button
                type="button"
                onClick={startNewThread}
                className="hidden rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100 sm:inline-flex dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
              >
                + {t.newThread}
              </button>
            )}
            <div
              role="group"
              aria-label="Language"
              className="inline-flex rounded-lg border border-slate-300 bg-slate-200/70 p-0.5 dark:border-zinc-800 dark:bg-zinc-900"
            >
              {(["fr", "en"] as const).map((code) => (
                <button
                  key={code}
                  type="button"
                  onClick={() => setLang(code)}
                  aria-pressed={lang === code}
                  className={`rounded-md px-2.5 py-1 text-xs font-semibold uppercase transition-colors ${
                    lang === code
                      ? "bg-white text-slate-950 shadow-xs dark:bg-zinc-800 dark:text-zinc-50"
                      : "text-slate-700 hover:text-slate-950 dark:text-zinc-400 dark:hover:text-zinc-100"
                  }`}
                >
                  {code}
                </button>
              ))}
            </div>
            <ThemeToggle />
          </div>
        </header>

        {/* Home / Empty State (Centered Perplexity Search) */}
        {!activeThread ? (
          <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center gap-8 px-4 py-12 sm:px-6 sm:py-16">
            <div className="flex flex-col items-center gap-3 text-center">
              <h1 className="max-w-2xl text-2xl font-semibold tracking-tight text-slate-950 sm:text-4xl dark:text-zinc-50">
                {t.heroTitle}
              </h1>
              <p className="max-w-xl text-sm leading-relaxed text-slate-700 sm:text-[15px] dark:text-zinc-400">
                {t.tagline}
              </p>
            </div>

            <div className="flex flex-col gap-2">
              {renderComposer("hero")}
              <p className="text-center text-[11px] text-slate-700 dark:text-zinc-500">
                {t.sendHint}
              </p>
            </div>

            <section className="flex flex-col gap-2.5" aria-label={t.examplesLabel}>
              <h2 className="text-center text-[11px] font-semibold uppercase tracking-wider text-slate-700 dark:text-zinc-500">
                {t.examplesLabel}
              </h2>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {t.examples.map((ex) => (
                  <button
                    key={ex.question}
                    type="button"
                    onClick={() => handlePickExample(ex)}
                    className="group flex flex-col justify-between gap-2 rounded-xl border border-slate-300 bg-white px-4 py-3 text-left transition-all hover:border-blue-300 hover:bg-blue-50/30 dark:border-zinc-800 dark:bg-zinc-900/60 dark:hover:border-blue-800 dark:hover:bg-blue-950/25"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`text-[11px] font-semibold ${
                          ex.nationality === "algerian"
                            ? "text-emerald-700 dark:text-emerald-400"
                            : "text-blue-600 dark:text-blue-400"
                        }`}
                      >
                        {ex.category}
                      </span>
                      <span
                        className="text-xs text-slate-300 transition-transform group-hover:translate-x-0.5 group-hover:text-blue-500 dark:text-zinc-600 dark:group-hover:text-blue-400"
                        aria-hidden="true"
                      >
                        →
                      </span>
                    </div>
                    <span className="text-xs leading-relaxed text-slate-700 group-hover:text-slate-950 dark:text-zinc-300 dark:group-hover:text-zinc-50">
                      {ex.question}
                    </span>
                  </button>
                ))}
              </div>
            </section>

            <div className="flex flex-wrap items-center justify-center gap-x-5 gap-y-2 pt-2 text-xs text-slate-700 dark:text-zinc-400">
              {t.trustPoints.map((point) => (
                <span key={point} className="inline-flex items-center gap-1.5">
                  <span className="h-1.5 w-1.5 rounded-full bg-blue-500" aria-hidden="true" />
                  {point}
                </span>
              ))}
            </div>
          </main>
        ) : (
          /* Active Multi-Turn Thread View */
          <>
            <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-8 px-4 pt-8 pb-12 sm:px-6">
              {activeThread.turns.map((turn, idx) => (
                <TurnCard
                  key={turn.id}
                  turn={turn}
                  isLatest={idx === activeThread.turns.length - 1}
                  disabled={isBusy}
                  onFollowUp={handleFollowUp}
                  onRetry={handleRetry}
                  loadingOffice={loadingOfficeTurnId === turn.id}
                  onSelectLocation={(commune) => void handleLocationChange(commune, turn.id)}
                />
              ))}
              <div ref={threadEndRef} />
            </main>

            {/* Sticky Bottom Follow-up Composer */}
            <div className="sticky bottom-0 z-20 border-t border-slate-300/85 bg-background/90 px-4 py-3 backdrop-blur-md sm:px-6 dark:border-zinc-800/70">
              <div className="mx-auto flex w-full max-w-3xl flex-col gap-1.5">
                {renderComposer("docked")}
                <p className="text-center text-[11px] text-slate-700 dark:text-zinc-500">
                  {t.licenceFooter}
                </p>
              </div>
            </div>
          </>
        )}

        {/* Footer on Home View */}
        {!activeThread && (
          <footer className="border-t border-slate-300/85 px-4 py-4 text-center text-xs text-slate-700 dark:border-zinc-800/70 dark:text-zinc-400">
            {t.licenceFooter}
          </footer>
        )}
      </div>
    </div>
  );
}
