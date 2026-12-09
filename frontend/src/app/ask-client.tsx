"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { FormEvent, KeyboardEvent, ReactNode, useEffect, useRef, useState } from "react";

import {
  AskResponse,
  CommuneOption,
  COPY,
  formatRetryAfter,
  JourneyStage,
  isTreatyNationality,
  Lang,
  LocalOffice,
  ModelId,
  NATIONALITY_ISO,
  NATIONALITY_ORDER,
  Nationality,
  PermitType,
  StarterExample,
} from "./i18n";
import { LocationPicker } from "./location-picker";
import { ThemeToggle } from "./theme-toggle";
import { AuthModal, AuthMode } from "./auth-modal";
import { ContextPatch, ThreadTurn, TurnCard } from "./turn-card";
import { BrandMark } from "../components/brand-mark";
import { LangToggle } from "../components/lang-toggle";
import { ModeSwitcher } from "../components/mode-switcher";
import { ModelSwitcher } from "../components/model-switcher";
import { SourcesPill } from "../components/sources-pill";
import { Select } from "../components/ui/select";
import { createClient } from "../lib/supabase/client";

// Fallback union of the backend catalog ids (`GET /models`): used to validate a
// persisted model before the catalog arrives. The actual default comes from the
// catalog; nothing here is treated as the default.
const MODELS = ["deepseek", "zai-glm-5-3", "deepseek-v4-1-flash-1017"] as const;

interface ModelsCatalog {
  default: ModelId;
  models: { id: ModelId }[];
}

const STORAGE_KEY = "permipath:session:v1";

/** True when the Supabase project env vars are set (build-time inlined NEXT_PUBLIC_*): without
 * them there is no account UI and every request stays anonymous. */
const SUPABASE_CONFIGURED = Boolean(
  process.env.NEXT_PUBLIC_SUPABASE_URL && process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
);

interface PersistedSession {
  lang: Lang;
  threads: Thread[];
  activeThreadId: string | null;
  model: ModelId | null;
}

function loadSession(): PersistedSession | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PersistedSession;
    if (!parsed || !Array.isArray(parsed.threads)) return null;
    // Turns still loading when the page closed can never finish: drop them.
    // A single malformed thread (e.g. saved by an older build) must not fail the
    // whole restore: drop that thread, keep the valid ones.
    parsed.threads = parsed.threads
      .filter((th) => th && Array.isArray(th.turns))
      .map((th) => ({
        ...th,
        permitType: th.permitType ?? "",
        turns: th.turns.filter((t) => t && t.status !== "loading"),
      }));
    // A session saved by an older or newer build may carry a model or lang this
    // build does not know: drop the model (null = the catalog default, resolved
    // once GET /api/models answers) and fall back to the default lang instead of
    // restoring a value the API would reject (model) or a missing copy table (lang).
    if (parsed.model == null || !MODELS.includes(parsed.model)) parsed.model = null;
    if (parsed.lang !== "fr" && parsed.lang !== "en") parsed.lang = "fr";
    return parsed;
  } catch {
    return null;
  }
}

interface Thread {
  id: string;
  title: string;
  nationality: Nationality;
  stage: JourneyStage | "";
  location: CommuneOption | null;
  permitType: PermitType | "";
  turns: ThreadTurn[];
}

/** Daily question quota. `used`/`remaining` are null until the first /ask
 *  response (200 body or 429 headers) reports them; the account tier applies
 *  as soon as the Supabase session is forwarded by the /api/ask proxy. */
interface QuotaState {
  limit: number;
  used: number | null;
  remaining: number | null;
}

function makeId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

/** Stable identity of a turn's local office, used to collapse repeated prefecture
 *  cards within one thread (first card stays full, later duplicates collapse). */
function officeKey(office: LocalOffice | null | undefined): string | null {
  if (!office) return null;
  return office.commune_code || office.office_name;
}

interface AskClientProps {
  statusSlot: ReactNode;
}

/** Monochrome stroke icon for a borderless starter row. */
function ExampleIcon({ name }: { name: StarterExample["icon"] }) {
  const cls =
    "h-4 w-4 shrink-0 text-zinc-400 transition-colors group-hover:text-[#1A56DB] dark:text-zinc-500 dark:group-hover:text-[#8AB4F8]";
  const common = {
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.8,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    className: cls,
    "aria-hidden": true as const,
  };
  switch (name) {
    case "briefcase":
      return (
        <svg {...common}>
          <rect x="3" y="7" width="18" height="13" rx="2.5" />
          <path d="M8.5 7V5.5A2.5 2.5 0 0 1 11 3h2a2.5 2.5 0 0 1 2.5 2.5V7" />
          <path d="M3 12.5h18" />
        </svg>
      );
    case "family":
      return (
        <svg {...common}>
          <circle cx="9" cy="8" r="3.2" />
          <path d="M3.5 19.5c.7-3 2.9-4.7 5.5-4.7s4.8 1.7 5.5 4.7" />
          <path d="M15.5 5.4a3.2 3.2 0 0 1 0 5.9" />
          <path d="M17.5 15.1c1.7.7 2.8 2.1 3.2 4.4" />
        </svg>
      );
    case "scale":
      return (
        <svg {...common}>
          <path d="M12 4v16" />
          <path d="M8 20h8" />
          <path d="M4 7h16" />
          <path d="m6.5 7-2.8 6a3 3 0 0 0 5.6 0L6.5 7Z" />
          <path d="m17.5 7-2.8 6a3 3 0 0 0 5.6 0l-2.8-6Z" />
        </svg>
      );
    case "treaty":
      return (
        <svg {...common}>
          <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
          <path d="M14 3v5h5" />
          <path d="M9 13h6" />
          <path d="M9 16.5h6" />
        </svg>
      );
    case "graduation":
      return (
        <svg {...common}>
          <path d="m2.5 9 9.5-4.5L21.5 9 12 13.5z" />
          <path d="M6.5 11.2V15c0 1.7 2.5 3 5.5 3s5.5-1.3 5.5-3v-3.8" />
          <path d="M21.5 9v5" />
        </svg>
      );
    case "residence":
      return (
        <svg {...common}>
          <path d="m3.5 10.5 8.5-7 8.5 7" />
          <path d="M5.5 9v11h13V9" />
          <path d="M10 20v-5.5h4V20" />
        </svg>
      );
  }
}

export function AskClient({ statusSlot }: AskClientProps) {
  // Initial render must match SSR (empty session); localStorage is read after mount to
  // avoid hydration mismatches.
  const [lang, setLang] = useState<Lang>("fr");
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  const [nationality, setNationality] = useState<Nationality>("unknown");
  const [stage, setStage] = useState<JourneyStage | "">("");
  const [location, setLocation] = useState<CommuneOption | null>(null);
  const [permitType, setPermitType] = useState<PermitType | "">("");
  // null = the backend default, resolved from GET /api/models on mount; an explicit
  // choice (switcher or restored session) is kept only while the catalog knows it.
  const [model, setModel] = useState<ModelId | null>(null);
  // The catalog default, null until /api/models answers (or forever when it is down).
  const [defaultModel, setDefaultModel] = useState<ModelId | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const pathname = usePathname();
  const [contextOpen, setContextOpen] = useState(false);
  // Account state: the Supabase Auth session lives in SSR cookies (no token in JS or
  // localStorage); only the e-mail is mirrored here for the account chip. Null until the
  // session resolves: the initial render matches SSR.
  const [accountEmail, setAccountEmail] = useState<string | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [quota, setQuota] = useState<QuotaState | null>(null);

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const threadEndRef = useRef<HTMLDivElement | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const t = COPY[lang];
  const activeThread = threads.find((th) => th.id === activeThreadId) ?? null;
  const activeTurnCount = activeThread?.turns.length ?? 0;
  const isBusy = activeThread?.turns.some((turn) => turn.status === "loading") ?? false;
  const trimmedLength = question.trim().length;
  // Context filters differing from their default — surfaced as a count badge on
  // the collapsed CONTEXTE accordion so active filters stay discoverable.
  const activeContextCount = [
    nationality !== "unknown",
    permitType !== "",
    stage !== "",
    location !== null,
  ].filter(Boolean).length;
  // What the switcher shows and highlights: an explicit choice, else the catalog
  // default, else the first fallback id (brief pre-catalog placeholder).
  const selectedModel: ModelId = model ?? defaultModel ?? MODELS[0];

  useEffect(() => {
    function onGlobalKeyDown(e: globalThis.KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setActiveThreadId(null);
        setQuestion("");
        setInputError(null);
        setStage("");
        setSidebarOpen(false);
        window.setTimeout(() => {
          textareaRef.current?.focus();
        }, 20);
      }
    }
    window.addEventListener("keydown", onGlobalKeyDown);
    return () => window.removeEventListener("keydown", onGlobalKeyDown);
  }, []);

  // Close the mobile drawer on every route change. The `/` shell stays mounted
  // across client-side navigations (cacheComponents), so without this the open
  // drawer would survive a / -> /check -> / round trip and, being z-40 over the
  // z-20 header, would cover the navbar's hamburger on mobile.
  useEffect(() => {
    setSidebarOpen(false);
  }, [pathname]);

  // Mobile virtual keyboard: with interactive-widget=resizes-content the dvh shell
  // already shrinks on Android Chrome; on iOS Safari the dynamic viewport does not
  // follow the keyboard, so pin the app shell to visualViewport.height while it is
  // smaller than the window (keyboard open). The composer then sits directly above
  // the keyboard the moment the textarea is focused, with no jump on first keystroke.
  useEffect(() => {
    const visualViewport = window.visualViewport;
    if (!visualViewport) return;
    const vv: VisualViewport = visualViewport;
    function applyViewportHeight() {
      const el = rootRef.current;
      if (!el) return;
      if (vv.height < window.innerHeight - 1) {
        el.style.height = `${vv.height}px`;
      } else {
        el.style.height = "";
      }
    }
    applyViewportHeight();
    vv.addEventListener("resize", applyViewportHeight);
    vv.addEventListener("scroll", applyViewportHeight);
    window.addEventListener("orientationchange", applyViewportHeight);
    return () => {
      vv.removeEventListener("resize", applyViewportHeight);
      vv.removeEventListener("scroll", applyViewportHeight);
      window.removeEventListener("orientationchange", applyViewportHeight);
    };
  }, []);

  useEffect(() => {
    if (activeTurnCount > 0) {
      threadEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
    }
  }, [activeTurnCount]);

  // Restore the persisted session after mount (client-only), then keep saving on change.
  // The restore runs in a microtask, not in the effect body: the initial render stays the
  // empty SSR-matching state, and the whole restored session commits together with
  // `hydrated` — so the save effect below first runs after hydration, with the restored
  // state, and a reload can never wipe saved history with an empty session.
  const [hydrated, setHydrated] = useState(false);
  useEffect(() => {
    queueMicrotask(() => {
      const session = loadSession();
      if (session) {
        setLang(session.lang);
        setThreads(session.threads);
        setActiveThreadId(session.activeThreadId);
        setModel(session.model);
      }
      setHydrated(true);
    });
  }, []);

  // Fetch the model catalog once on mount: the default answer model comes from the
  // backend (`GET /models`), never from a hardcoded id. A session-persisted or
  // explicitly chosen model is kept only while the catalog still lists it; anything
  // else falls back to the catalog default.
  useEffect(() => {
    let cancelled = false;
    fetch("/api/models", { cache: "no-store" })
      .then((res) => (res.ok ? (res.json() as Promise<ModelsCatalog>) : null))
      .then((catalog) => {
        if (cancelled || !catalog || !Array.isArray(catalog.models)) return;
        const ids = catalog.models.map((entry) => entry.id);
        const fallback =
          ids.find((id) => id === catalog.default) ?? ids[0] ?? null;
        setDefaultModel(fallback);
        setModel((current) => (current != null && ids.includes(current) ? current : null));
      })
      .catch(() => {
        // Catalog unreachable: keep the restored/placeholder state; /api/ask then
        // omits the model field so the backend default applies.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Supabase Auth session (cookie-based SSR): resolve the current session once, then
  // follow auth state changes (sign-in / sign-out / token refresh). Without the Supabase
  // env vars (local dev without a project) the user simply stays anonymous.
  useEffect(() => {
    if (!SUPABASE_CONFIGURED) {
      return;
    }
    const supabase = createClient();
    let cancelled = false;
    void supabase.auth.getSession().then(({ data }) => {
      if (cancelled) return;
      setAccountEmail(data.session?.user.email ?? null);
    });
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((_event, session) => {
      setAccountEmail(session?.user.email ?? null);
      if (!session) setQuota(null); // signed out: the next /ask reports the anonymous quota
    });
    return () => {
      cancelled = true;
      subscription.unsubscribe();
    };
  }, []);

  // Persist the session locally so a reload keeps threads and the active conversation.
  // Browser-only storage: nothing is sent to the server. The first run happens only
  // after hydration, together with the restored state, so a reload can never wipe
  // saved history with an empty session.
  useEffect(() => {
    if (!hydrated) return;
    try {
      const payload: PersistedSession = { lang, threads, activeThreadId, model };
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
    } catch {
      // Storage blocked or full: the previous stored session stays intact and the
      // session lives in memory for this visit.
    }
  }, [hydrated, lang, threads, activeThreadId, model]);

  function autoResize(el: HTMLTextAreaElement | null) {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }

  function startNewThread() {
    setActiveThreadId(null);
    setQuestion("");
    setInputError(null);
    // A fresh question starts from a blank slate: an old stage or a previously
    // detected bilateral regime must not bleed in.
    setNationality("unknown");
    setStage("");
    setPermitType("");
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
    setPermitType(thread.permitType);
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
    permit: PermitType | "",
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
      permitType: permit,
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
          return {
            ...th,
            nationality: nat,
            stage: stg,
            location: loc,
            permitType: permit,
            turns: nextTurns,
          };
        }),
      );
    } else {
      const newThread: Thread = {
        id: threadId,
        title: cleaned.length > 56 ? `${cleaned.slice(0, 56)}…` : cleaned,
        nationality: nat,
        stage: stg,
        location: loc,
        permitType: permit,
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
        headers: {
          "Content-Type": "application/json",
          // The /api/ask proxy reads the Supabase session from the cookies and forwards
          // the access token as a Bearer header itself — signed-in users get the higher
          // account daily limit without the client handling any token.
        },
        body: JSON.stringify({
          question: cleaned,
          fallback_lang: currentLang,
          nationality: nat,
          ...(NATIONALITY_ISO[nat] ? { nationality_code: NATIONALITY_ISO[nat] } : {}),
          ...(permit ? { permit_type: permit } : {}),
          // Omit the model when it equals the backend default (or is unresolved) so
          // the backend's own default applies, including after a backend-side change.
          ...(model && model !== defaultModel ? { model } : {}),
          ...(loc ? { commune_code: loc.code } : {}),
          ...(stg ? { stage: stg } : {}),
          ...(history.length > 0 ? { history } : {}),
        }),
      });

      if (response.status === 429) {
        const hint = formatRetryAfter(response.headers.get("retry-after"), currentLang);
        // The proxy copies the backend's quota counters onto the 429 too: keep the
        // pill accurate even on the refusal (remaining is typically 0 here).
        const remaining = Number.parseInt(response.headers.get("x-quota-remaining") ?? "", 10);
        const limit = Number.parseInt(response.headers.get("x-quota-limit") ?? "", 10);
        if (Number.isFinite(remaining) && Number.isFinite(limit) && limit > 0) {
          setQuota({ limit, used: null, remaining });
        }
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
      // Track the daily quota for the pill next to the composer (best effort:
      // older backends simply omit the field).
      if (
        data.quota &&
        typeof data.quota.limit === "number" &&
        typeof data.quota.remaining === "number"
      ) {
        setQuota({
          limit: data.quota.limit,
          used: typeof data.quota.used === "number" ? data.quota.used : null,
          remaining: data.quota.remaining,
        });
      }
      // Switch UI language to match the detected prompt language
      if (data.lang_detected !== false && data.lang !== lang) {
        setLang(data.lang);
      }
      // If the backend detected bilateral agreement governance, keep that context on the thread
      const regimeToNationality: Partial<Record<string, Nationality>> = {
        algerian_1968: "algerian",
        tunisian_1988: "tunisian",
        moroccan_1987: "moroccan",
      };
      const detectedNat =
        (data.regime_id ? regimeToNationality[data.regime_id] : undefined) ??
        (data.governing === "agreement" ? "algerian" : undefined);
      if (detectedNat && nat === "unknown") {
        setNationality(detectedNat);
        setThreads((prev) =>
          prev.map((th) => (th.id === threadId ? { ...th, nationality: detectedNat } : th)),
        );
      }
      updateTurn({
        status: "done",
        response: data,
        error: undefined,
        ...(detectedNat && nat === "unknown" ? { nationality: detectedNat } : {}),
      });
    } catch {
      updateTurn({ status: "error", error: copy.errors.unreachable });
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isBusy) return;
    void runTurn(question, nationality, stage, permitType, lang, activeThreadId);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // IME composition (FR accents, CJK input methods) uses Enter to confirm a candidate:
    // never submit while composing.
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    if (event.key === "Enter" && !event.shiftKey && !isBusy) {
      event.preventDefault();
      if (trimmedLength >= 5) {
        void runTurn(question, nationality, stage, permitType, lang, activeThreadId);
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
    void runTurn(example.question, nextNat, nextStage, permitType, lang, null);
  }

  function handleFollowUp(followUpQuestion: string) {
    if (isBusy || !activeThread) return;
    void runTurn(followUpQuestion, nationality, stage, permitType, lang, activeThread.id);
  }

  function handleRetry(turn: ThreadTurn) {
    if (isBusy || !activeThread) return;
    void runTurn(
      turn.question,
      turn.nationality,
      turn.stage,
      turn.permitType ?? permitType,
      turn.lang,
      activeThread.id,
      turn.id,
      turn.location ?? location,
    );
  }

  /** Structured context collection (backend `missing_context`): replaces the turn in place
   *  by re-running the SAME question with the newly provided context — a clean re-run, not
   *  an intake-question answer sent back as user text. */
  function handleRerunWithContext(turn: ThreadTurn, patch: ContextPatch) {
    if (isBusy || !activeThread) return;
    const nat = patch.nationality;
    const permit = patch.permitType;
    const loc = patch.location;
    setNationality(nat);
    setPermitType(permit);
    setLocation(loc);
    void runTurn(turn.question, nat, turn.stage, permit, turn.lang, activeThread.id, turn.id, loc);
  }

  /** Thumbs feedback on a turn's logged query (POST /feedback, optimistic — the first
   *  vote wins server-side; the local state records it for this visit). */
  function handleFeedback(turn: ThreadTurn, value: "up" | "down") {
    const queryLogId = turn.response?.query_log_id;
    if (!queryLogId || turn.feedback) return;
    setThreads((prev) =>
      prev.map((th) => ({
        ...th,
        turns: th.turns.map((t) => (t.id === turn.id ? { ...t, feedback: value } : t)),
      })),
    );
    fetch("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query_log_id: queryLogId, feedback: value }),
    }).catch(() => {
      // Non-fatal: the vote stays local for this visit.
    });
  }

  /** Sign out of Supabase Auth; the session cookies are cleared and the account chip
   *  disappears via the auth-state listener. */
  function handleSignOut() {
    if (!SUPABASE_CONFIGURED) {
      return;
    }
    void createClient().auth.signOut();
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
    }
  }

  /** Small pill with the daily question quota, shown above the composer once the
   *  backend has reported counters (200 body or 429 headers). */
  const quotaPill =
    quota && quota.remaining !== null && quota.limit > 0 ? (
      <div className="flex justify-center">
        <span className="inline-flex items-center rounded-full border border-black/[0.07] bg-white/80 px-2.5 py-0.5 text-[11px] text-[#5F6368] dark:border-zinc-800 dark:bg-zinc-900/80 dark:text-zinc-400">
          {t.quotaRemaining(quota.remaining, quota.limit)}
        </span>
      </div>
    ) : null;

  function renderComposer(mode: "hero" | "docked") {
    const isHero = mode === "hero";
    return (
      <form
        onSubmit={handleSubmit}
        data-thinking={isBusy ? "true" : "false"}
        className="ask-composer relative flex flex-col rounded-[28px] border border-black/[0.07] bg-white/90 shadow-[0_4px_24px_rgba(15,23,42,0.06)] backdrop-blur-xl transition-all focus-within:ring-[3px] focus-within:ring-[#1A56DB]/25 dark:border-zinc-800 dark:bg-zinc-900/90"
      >
        {inputError && (
          <p className="px-4 pt-2.5 text-xs text-red-600 dark:text-red-400" role="alert">
            {inputError}
          </p>
        )}

        {/* Two-row composer: full-width input on top, character counter and send
            button on a bottom action bar — the textarea is never crushed, even on
            narrow screens. Model selection lives in the header ModelSwitcher. */}
        <div className="px-3 pt-3">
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
            onFocus={(e) => {
              // Fallback for browsers where the shell did not resize with the
              // keyboard: make sure the input itself is on screen immediately.
              e.currentTarget.scrollIntoView({ block: "nearest" });
            }}
            placeholder={isHero ? t.questionPlaceholder : t.followUpPlaceholder}
            disabled={isBusy}
            aria-label={isHero ? t.questionPlaceholder : t.followUpPlaceholder}
            className="max-h-[168px] min-h-7 w-full resize-none bg-transparent px-1.5 pb-0.5 text-[15px] leading-relaxed text-[#1F1F1F] placeholder:text-[#5F6368] focus:outline-none disabled:opacity-60 dark:text-zinc-50 dark:placeholder:text-zinc-500"
          />
        </div>

        <div className="flex items-center gap-1.5 px-3 pb-2">
          {trimmedLength > 800 && (
            <span
              className={`mr-auto shrink-0 font-mono text-[11px] ${
                trimmedLength > 1000
                  ? "text-red-600 dark:text-red-400"
                  : "text-[#5F6368] dark:text-zinc-500"
              }`}
            >
              {trimmedLength}/1000
            </span>
          )}
          <button
            type="submit"
            disabled={isBusy || trimmedLength < 5 || trimmedLength > 1000}
            aria-label={t.askButton}
            className={`inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#1A56DB] text-white shadow-xs transition-all hover:bg-[#1E40AF] disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[#5F6368] dark:disabled:bg-zinc-800 dark:disabled:text-zinc-600 ${trimmedLength > 800 ? "" : "ml-auto"}`}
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
      </form>
    );
  }

  return (
    <div ref={rootRef} className="flex h-dvh overflow-hidden bg-background text-foreground">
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
        className={`fixed inset-y-0 left-0 z-40 flex w-64 shrink-0 flex-col border-r border-black/[0.06] bg-[#F4F6F9] transition-transform duration-200 md:sticky md:top-0 md:h-screen md:translate-x-0 dark:border-zinc-800/80 dark:bg-zinc-950 ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex h-14 items-center justify-between px-4">
          <button
            type="button"
            onClick={startNewThread}
            className="flex items-center gap-2.5 text-left"
          >
            <BrandMark size={28} />
            <span className="text-[15px] font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-50">
              PermiPath
            </span>
          </button>
          <button
            type="button"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close menu"
            className="rounded-lg p-1.5 text-[#5F6368] hover:bg-black/[0.04] md:hidden dark:text-zinc-400 dark:hover:bg-zinc-800"
          >
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4" aria-hidden="true"><path d="M18 6 6 18" /><path d="m6 6 12 12" /></svg>
          </button>
        </div>

        <div className="px-3 pb-3">
          <button
            type="button"
            onClick={startNewThread}
            className="flex w-full items-center justify-between rounded-xl border border-black/[0.07] bg-white/80 px-3 py-2 text-xs font-medium text-[#1F1F1F] transition-all hover:bg-white hover:shadow-sm dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            <span className="inline-flex items-center gap-2">
              <span className="text-sm leading-none" aria-hidden="true">
                +
              </span>
              {t.newThread}
            </span>
            <kbd className="hidden rounded border border-black/[0.07] bg-white px-1.5 py-0.5 font-mono text-[10px] text-[#5F6368] sm:inline dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-500">
              ⌘K
            </kbd>
          </button>
        </div>

        {/* Mobile-only mode / model / language controls — on desktop these live
            borderless in the header, so they are hidden here at md and up */}
        <div className="flex flex-col gap-1.5 px-3 pb-3 md:hidden">
          <ModeSwitcher lang={lang} variant="drawer" />
          <div className="flex items-center justify-between px-1.5 pt-1">
            <ModelSwitcher lang={lang} model={selectedModel} onModelChange={setModel} disabled={isBusy} />
            <LangToggle lang={lang} onChange={setLang} />
          </div>
        </div>

        {/* Collapsible context section */}
        <div className="px-3 pb-3">
          <button
            type="button"
            onClick={() => setContextOpen((v) => !v)}
            aria-expanded={contextOpen}
            className="flex w-full items-center justify-between rounded-lg px-1.5 py-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#5F6368] transition-colors hover:bg-black/[0.04] dark:text-zinc-500 dark:hover:bg-zinc-900"
          >
            <span className="inline-flex items-center gap-1.5">
              {t.contextHeading}
              {!contextOpen && activeContextCount > 0 && (
                <span className="rounded-full bg-[#D3E3FD] px-1.5 py-0.2 text-[10px] font-semibold text-[#1E40AF] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]">
                  {activeContextCount}
                </span>
              )}
            </span>
            <svg
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              className={`h-3.5 w-3.5 transition-transform duration-200 ${contextOpen ? "rotate-180" : ""}`}
              aria-hidden="true"
            >
              <path d="m6 9 6 6 6-6" />
            </svg>
          </button>
          {contextOpen && (
            <div className="mt-1.5 flex flex-col gap-2.5 rounded-xl border border-black/[0.06] bg-white/60 p-2.5 dark:border-zinc-800/80 dark:bg-zinc-900/40">
              {/* Nationality */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.nationalityLabel}
                </span>
                <Select
                  value={nationality}
                  size="sm"
                  className="w-full"
                  ariaLabel={t.nationalityLabel}
                  options={NATIONALITY_ORDER.map((nat) => ({
                    value: nat,
                    label: t.nationalityOptions[nat],
                  }))}
                  onChange={(next) => {
                    setNationality(next as Nationality);
                    if (activeThread) {
                      setThreads((prev) =>
                        prev.map((th) =>
                          th.id === activeThread.id
                            ? { ...th, nationality: next as Nationality }
                            : th,
                        ),
                      );
                    }
                  }}
                />
              </div>

              {/* Permit type */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.permitTypeLabel}
                </span>
                <Select
                  value={permitType}
                  size="sm"
                  className="w-full"
                  ariaLabel={t.permitTypeLabel}
                  options={[
                    { value: "", label: t.permitTypeAny },
                    ...(
                      [
                        "student",
                        "employee",
                        "pluriannual",
                        "visitor",
                        "private_family",
                        "receipt",
                        "other",
                      ] as PermitType[]
                    ).map((p) => ({ value: p, label: t.permitTypeOptions[p] })),
                  ]}
                  onChange={(next) => {
                    setPermitType(next as PermitType | "");
                    if (activeThread) {
                      setThreads((prev) =>
                        prev.map((th) =>
                          th.id === activeThread.id
                            ? { ...th, permitType: next as PermitType | "" }
                            : th,
                        ),
                      );
                    }
                  }}
                />
              </div>

              {/* Journey stage */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.stageLabel}
                </span>
                <Select
                  value={stage}
                  size="sm"
                  className="w-full"
                  ariaLabel={t.stageLabel}
                  options={[
                    { value: "", label: t.stageAny },
                    ...(Object.keys(t.stages) as JourneyStage[]).map((s) => ({
                      value: s,
                      label: t.stages[s],
                    })),
                  ]}
                  onChange={(next) => {
                    setStage(next as JourneyStage | "");
                    if (activeThread) {
                      setThreads((prev) =>
                        prev.map((th) =>
                          th.id === activeThread.id ? { ...th, stage: next as JourneyStage | "" } : th,
                        ),
                      );
                    }
                  }}
                />
              </div>

              {/* Location */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.cityLabel}
                </span>
                <LocationPicker
                  lang={lang}
                  value={location}
                  disabled={isBusy}
                  onChange={(commune) => {
                    void handleLocationChange(commune);
                  }}
                />
              </div>
            </div>
          )}
        </div>

        {/* History list - always visible in left sidebar */}
        <div className="flex flex-1 flex-col gap-1.5 overflow-y-auto px-3 py-2">
          <div className="flex items-center justify-between px-1.5 pb-1">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[#5F6368] dark:text-zinc-500">
              {t.sections.history}
              {threads.length > 0 && (
                <span className="rounded-full bg-[#D3E3FD] px-1.5 py-0.2 text-[10px] font-semibold text-[#1E40AF] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]">
                  {t.sections.historyCount(threads.length)}
                </span>
              )}
              <span
                title={t.sessionPrivacyHint}
                role="img"
                aria-label={t.sessionPrivacyHint}
                className="inline-flex text-slate-400 dark:text-zinc-600"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-3 w-3"
                  aria-hidden="true"
                >
                  <rect width="18" height="11" x="3" y="11" rx="2" ry="2" />
                  <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                </svg>
              </span>
            </span>
          </div>
          {threads.length === 0 ? (
            <p className="px-1.5 py-1 text-xs leading-relaxed text-[#5F6368] dark:text-zinc-500">
              {t.emptyThreads}
            </p>
          ) : (
            <ul className="flex flex-col gap-0.5">
              {threads.map((th) => {
                const isActive = th.id === activeThreadId;
                return (
                  <li key={th.id} className="group relative">
                    <button
                      type="button"
                      onClick={() => selectThread(th)}
                      className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-2 pr-7 text-left text-xs transition-colors ${
                        isActive
                          ? "bg-[#E8F0FE] font-medium text-[#174EA6] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]"
                          : "text-[#5F6368] hover:bg-black/[0.04] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
                      }`}
                    >
                      <span
                        className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                          isTreatyNationality(th.nationality)
                            ? "bg-emerald-500"
                            : isActive
                              ? "bg-[#1A56DB]"
                              : "bg-black/[0.12] dark:bg-zinc-700"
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
                      className="absolute top-1/2 right-1.5 -translate-y-1/2 rounded p-1 text-[#5F6368] opacity-0 transition-opacity hover:bg-black/[0.06] hover:text-[#1F1F1F] group-hover:opacity-100 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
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
                        <path d="M18 6 6 18" />
                        <path d="m6 6 12 12" />
                      </svg>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {/* Sidebar Footer — account row (sign in / create account, or account chip
            + sign-out) above the Métriques + API status row. The local-storage
            privacy note lives as a tooltip on the lock icon next to HISTORIQUE. */}
        <div className="flex flex-col gap-2 border-t border-black/[0.06] p-3 dark:border-zinc-800/80">
          {SUPABASE_CONFIGURED &&
            (accountEmail ? (
            <div className="flex items-center justify-between gap-2">
              <span
                title={accountEmail ?? t.account.accountTitle}
                className="inline-flex min-w-0 items-center gap-1.5 rounded-full border border-black/[0.07] bg-white/80 px-2.5 py-1 text-[11px] text-[#1F1F1F] dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  className="h-3 w-3 shrink-0"
                  aria-hidden="true"
                >
                  <circle cx="12" cy="8" r="4" />
                  <path d="M4 21c.8-4 4-6.5 8-6.5s7.2 2.5 8 6.5" />
                </svg>
                <span className="truncate">{accountEmail ?? t.account.accountTitle}</span>
              </span>
              <button
                type="button"
                onClick={handleSignOut}
                className="shrink-0 rounded-lg px-2 py-1.5 text-xs font-medium text-[#5F6368] transition-colors hover:bg-black/[0.04] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
              >
                {t.account.signOut}
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => {
                setAuthMode("login");
                setAuthModalOpen(true);
              }}
              className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-black/[0.07] bg-white/80 px-3 py-2 text-xs font-medium text-[#1F1F1F] transition-all hover:bg-white hover:shadow-sm dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-200 dark:hover:bg-zinc-800"
            >
              {t.account.signIn} / {t.account.createAccount}
            </button>
          ))}
          <div className="flex items-center justify-between gap-2">
          <Link
            href="/metrics"
            className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2 py-1.5 text-xs font-medium text-[#5F6368] transition-colors hover:bg-black/[0.04] hover:text-[#1F1F1F] dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-100"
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
          <div className="flex shrink-0 items-center whitespace-nowrap">{statusSlot}</div>
          </div>
        </div>
      </aside>

      {/* Main Column */}
      <div className="relative flex min-w-0 flex-1 flex-col">
        {/* French tricolor aurora backdrop — spans the full main column on the
            home view and stays subtly alive behind active threads */}
        <div
          className="flag-backdrop pointer-events-none absolute inset-0 overflow-hidden"
          data-thinking={isBusy ? "true" : "false"}
          data-active={activeThread ? "true" : "false"}
          aria-hidden="true"
        >
          <div className="flag-blob flag-blob-a -top-40 -left-40 h-[36rem] w-[36rem]" />
          <div className="flag-blob flag-blob-b top-[30%] left-[45%] h-[30rem] w-[30rem]" />
          <div className="flag-blob flag-blob-c -bottom-40 -right-40 h-[36rem] w-[36rem]" />
        </div>
        {/* Quiet borderless top bar — no divider, no boxed widgets. On mobile the
            wordmark lives here (the sidebar is a drawer); mode, model and language
            controls move into the drawer, on desktop they stay borderless here. */}
        <header className="sticky top-0 z-20 flex h-14 shrink-0 items-center justify-between gap-3 bg-background/90 px-4 backdrop-blur-md sm:px-6">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              aria-label="Open menu"
              className="inline-flex h-9 w-9 items-center justify-center rounded-full text-[#5F6368] transition-colors hover:bg-black/[0.045] md:hidden dark:text-zinc-300 dark:hover:bg-white/[0.07]"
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
            <span className="flex items-center gap-2 md:hidden">
              <BrandMark size={22} />
              <span className="text-[15px] font-semibold tracking-tight text-[#1F1F1F] dark:text-zinc-50">
                PermiPath
              </span>
            </span>
            {activeThread && (
              <span className="truncate text-sm font-medium text-[#1F1F1F] dark:text-zinc-300">
                {activeThread.title}
              </span>
            )}
          </div>

          <div className="hidden md:block">
            <ModeSwitcher lang={lang} />
          </div>

          <div className="flex items-center gap-1">
            <div className="hidden items-center gap-1 md:flex">
              <ModelSwitcher
                lang={lang}
                model={selectedModel}
                onModelChange={setModel}
                disabled={isBusy}
                align="right"
              />
              <LangToggle lang={lang} onChange={setLang} />
            </div>
            <ThemeToggle />
          </div>
        </header>

        {/* Home / Empty State: viewport-locked (h-dvh), the middle column scrolls
            only if it overflows, and the composer is docked at the bottom. On md+
            the column is a flex column and the hero block carries auto margins,
            so it centers vertically between the top bar and the composer; below
            md the block layout (top-aligned) is unchanged. */}
        {!activeThread ? (
          <>
            <main className="min-h-0 flex-1 overflow-y-auto md:flex md:flex-col">
              <div className="m-auto flex w-full max-w-3xl flex-col gap-8 px-4 py-10 sm:px-6 sm:py-12">
                <div className="flex flex-col items-center gap-2.5 text-center">
                  <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-[#5F6368] dark:text-zinc-500">
                    {t.heroCaption}
                  </p>
                  <h1 className="max-w-2xl text-[28px] font-medium tracking-[-0.02em] text-[#1F1F1F] sm:text-4xl dark:text-zinc-50">
                    {t.heroTitle}
                  </h1>
                  <p className="hidden max-w-xl text-sm leading-relaxed text-[#5F6368] sm:block sm:text-[15px] dark:text-zinc-400">
                    {t.tagline}
                  </p>
                </div>

                {/* Borderless starter rows: icon + one-line label, no cards, no
                    section heading */}
                <section aria-label={t.examplesLabel}>
                  <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
                    {t.examples.map((ex) => (
                      <button
                        key={ex.question}
                        type="button"
                        onClick={() => handlePickExample(ex)}
                        className="group flex items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors hover:bg-black/[0.04] dark:hover:bg-white/[0.06]"
                      >
                        <ExampleIcon name={ex.icon} />
                        <span className="truncate text-sm text-[#1F1F1F]/80 transition-colors group-hover:text-[#1F1F1F] dark:text-zinc-300 dark:group-hover:text-zinc-50">
                          {ex.short}
                        </span>
                        <span
                          className="ml-auto shrink-0 text-xs text-black/[0.2] transition-transform group-hover:translate-x-0.5 group-hover:text-[#1A56DB] dark:text-zinc-600 dark:group-hover:text-[#8AB4F8]"
                          aria-hidden="true"
                        >
                          →
                        </span>
                      </button>
                    ))}
                  </div>
                </section>

                {/* Static trust strip: the 5 public data sources, centered below
                    the starter rows */}
                <div className="flex justify-center">
                  <SourcesPill lang={lang} />
                </div>
              </div>
            </main>

            {/* Bottom-docked composer on the empty state too (Gemini-style) */}
            <div className="relative z-20 shrink-0 px-4 pt-2 pb-3 sm:px-6">
              <div
                className="pointer-events-none absolute inset-x-0 bottom-0 h-28 bg-gradient-to-t from-background via-background/85 to-transparent"
                aria-hidden="true"
              />
              <div className="relative mx-auto flex w-full max-w-3xl flex-col gap-1.5">
                {quotaPill}
                {renderComposer("hero")}
                <p className="text-center text-[11px] text-[#5F6368] dark:text-zinc-500">
                  {t.privacyNotice}
                </p>
                <p className="text-center text-[11px] text-[#5F6368] dark:text-zinc-500">
                  {t.licenceFooter}
                </p>
              </div>
            </div>
          </>
        ) : (
          /* Active Multi-Turn Thread View */
          <>
            <main className="mx-auto flex w-full max-w-3xl min-h-0 flex-1 flex-col gap-8 overflow-y-auto px-4 pt-8 pb-6 sm:px-6">
              {activeThread.turns.map((turn, idx) => {
                const currentKey = officeKey(turn.response?.local_office);
                return (
                  <TurnCard
                    key={turn.id}
                    turn={turn}
                    isLatest={idx === activeThread.turns.length - 1}
                    disabled={isBusy}
                    onFollowUp={handleFollowUp}
                    onRetry={handleRetry}
                    onRerunWithContext={handleRerunWithContext}
                    onFeedback={handleFeedback}
                    collapseOfficeCard={Boolean(
                      currentKey &&
                        activeThread.turns
                          .slice(0, idx)
                          .some((prev) => officeKey(prev.response?.local_office) === currentKey),
                    )}
                  />
                );
              })}
              <div ref={threadEndRef} />
            </main>

            {/* Bottom-docked composer (Gemini-style): a compact centered bar,
                not a full-width strip */}
            <div className="relative z-20 shrink-0 px-4 pt-2 pb-3 sm:px-6">
              <div
                className="pointer-events-none absolute inset-x-0 bottom-0 h-28 bg-gradient-to-t from-background via-background/85 to-transparent"
                aria-hidden="true"
              />
              <div className="relative mx-auto flex w-full max-w-3xl flex-col gap-1.5">
                {quotaPill}
                {renderComposer("docked")}
                <p className="text-center text-[11px] text-[#5F6368] dark:text-zinc-500">
                  {t.privacyNotice}
                </p>
                <p className="text-center text-[11px] text-[#5F6368] dark:text-zinc-500">
                  {t.licenceFooter}
                </p>
              </div>
            </div>
          </>
        )}

      </div>

      {/* Sign-in / create-account / reset-password dialog (Supabase Auth) */}
      <AuthModal
        lang={lang}
        open={authModalOpen}
        mode={authMode}
        onClose={() => setAuthModalOpen(false)}
        onModeChange={setAuthMode}
      />
    </div>
  );
}
