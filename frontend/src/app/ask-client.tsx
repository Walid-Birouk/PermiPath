"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { FormEvent, KeyboardEvent, ReactNode, useCallback, useEffect, useRef, useState } from "react";

import {
  AskResponse,
  CommuneOption,
  COPY,
  formatRetryAfter,
  JourneyStage,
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
import { AccountModal } from "./account-modal";
import { AuthModal, AuthMode } from "./auth-modal";
import { ContextPatch, ThreadTurn, TurnCard } from "./turn-card";
import { DossierStrip } from "./dossier-strip";
import { BrandMark } from "../components/brand-mark";
import {
  applyUiEditsPreview,
  emptyState,
  stateFromLegacyDossier,
  stateFromLegacyThread,
  type ConversationState,
  type DerivedProfile,
  type Dossier,
  type NationalityLabel,
} from "../lib/dossier";
import {
  ArrowUpIcon,
  BriefcaseIcon,
  ChartLineIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  CloseIcon,
  FamilyIcon,
  GraduationCapIcon,
  LockIcon,
  MenuIcon,
  ResidenceIcon,
  ScaleIcon,
  TreatyIcon,
  UserIcon,
  type IconProps,
} from "../components/icons";
import { LangToggle } from "../components/lang-toggle";
import { ModeSwitcher } from "../components/mode-switcher";
import { ModelSwitcher } from "../components/model-switcher";
import { SourcesPill } from "../components/sources-pill";
import { Select } from "../components/ui/select";
import { createClient } from "../lib/supabase/client";
import { supabaseConfig } from "../lib/supabase/config";

// Fallback union of the backend catalog ids (`GET /models`): used to validate a
// persisted model before the catalog arrives. The actual default comes from the
// catalog; nothing here is treated as the default.
const MODELS = ["deepseek", "zai-glm-5-3", "deepseek-v4-1-flash-1017"] as const;

interface ModelsCatalog {
  default: ModelId;
  models: { id: ModelId }[];
}

// Phase 4: the session now persists the single-source-of-truth `state`/`derived`
// per thread. v1 sessions (flat nationality/stage/permitType/location + legacy
// dossier) are migrated on read and re-saved under v2.
const STORAGE_KEY = "permipath:session:v2";
const LEGACY_STORAGE_KEY = "permipath:session:v1";

/** True when the Supabase project env vars are set and valid (build-time inlined
 * NEXT_PUBLIC_*): without them there is no account UI and every request stays anonymous.
 * A malformed URL counts as not configured — supabase-js would throw on client creation. */
const SUPABASE_CONFIGURED = supabaseConfig() !== null;

interface PersistedSession {
  lang: Lang;
  threads: Thread[];
  activeThreadId: string | null;
  model: ModelId | null;
}

/** Loose shape of a persisted thread as written by either the v2 build (state/derived)
 *  or the v1 build (flat context fields + legacy dossier). */
interface PersistedThreadShape {
  id: string;
  title: string;
  turns: ThreadTurn[];
  // v2 shape:
  state?: ConversationState;
  derived?: DerivedProfile | null;
  pendingUiEdits?: Record<string, unknown>;
  // v1 shape (migrated away):
  nationality?: Nationality;
  stage?: JourneyStage | "";
  permitType?: PermitType | "";
  location?: CommuneOption | null;
  dossier?: Dossier | null;
}

/** Map a persisted thread (v1 or v2) onto the Phase-4 thread shape. v1 threads are
 *  migrated: flat context fields + legacy dossier fold into `state` via
 *  `stateFromLegacyThread`; `derived` stays null until the next backend turn
 *  recomputes it. */
function migratePersistedThread(th: PersistedThreadShape): Thread {
  return {
    id: th.id,
    title: th.title,
    state: th.state ?? stateFromLegacyThread(th),
    derived: th.derived ?? null,
    pendingUiEdits: th.pendingUiEdits ?? {},
    turns: th.turns.filter((t) => t && t.status !== "loading"),
  };
}

function loadSession(): PersistedSession | null {
  if (typeof window === "undefined") return null;
  try {
    // v2 first; fall back to a v1 session (migrated thread-by-thread below).
    const raw =
      window.localStorage.getItem(STORAGE_KEY) ?? window.localStorage.getItem(LEGACY_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as PersistedSession & { threads: PersistedThreadShape[] };
    if (!parsed || !Array.isArray(parsed.threads)) return null;
    // Turns still loading when the page closed can never finish: drop them.
    // A single malformed thread (e.g. saved by an older build) must not fail the
    // whole restore: drop that thread, keep the valid ones.
    parsed.threads = parsed.threads
      .filter((th) => th && Array.isArray(th.turns))
      .map(migratePersistedThread);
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
  /** Single source of truth for the conversation context: the last `AskResponse.state`
   *  (ConversationState JSON), sent back as `AskRequest.state` on every turn.
   *  The duplicated flat fields (nationality/stage/permitType/location/dossier) are
   *  gone — they live inside `state` now. */
  state: ConversationState;
  /** Server-computed derived profile (`AskResponse.derived`); display only. */
  derived: DerivedProfile | null;
  /** Explicit UI edits (sidebar selects, location picker, missing-context chips,
   *  reset) not yet confirmed by a 200 response; sent as `ui_edits` on the next
   *  turn and cleared when the response's `state` arrives. An explicit `null`
   *  clears the field. */
  pendingUiEdits: Record<string, unknown>;
  turns: ThreadTurn[];
}

/** Treaty nationality labels (bilateral agreements) — drives the green dot on a
 *  thread row, derived from the server-computed `derived.nationality_label`. */
const TREATY_LABELS: ReadonlySet<NationalityLabel> = new Set(["algerian", "tunisian", "moroccan"]);

/** Map a state nationality ISO code back to the sidebar's Nationality select value. */
function nationalityFromIso(iso: string | null | undefined): Nationality {
  switch (iso) {
    case "DZ":
      return "algerian";
    case "TN":
      return "tunisian";
    case "MA":
      return "moroccan";
    case null:
    case undefined:
    case "":
      return "unknown";
    default:
      return "other";
  }
}

/** Daily question quota. `used`/`remaining` are null until the first /ask
 *  response (200 body or 429 headers) reports them; the account tier applies
 *  as soon as the Supabase session is forwarded by the /api/ask proxy.
 *  `tier` comes from the read-only `GET /api/quota` (null until it answers). */
interface QuotaState {
  limit: number;
  used: number | null;
  remaining: number | null;
  tier?: "anonymous" | "account";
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
  const common: IconProps = {
    className:
      "h-4 w-4 shrink-0 text-zinc-400 transition-colors group-hover:text-[#1A56DB] dark:text-zinc-500 dark:group-hover:text-[#8AB4F8]",
    strokeWidth: 1.8,
  };
  switch (name) {
    case "briefcase":
      return <BriefcaseIcon {...common} />;
    case "family":
      return <FamilyIcon {...common} />;
    case "scale":
      return <ScaleIcon {...common} />;
    case "treaty":
      return <TreatyIcon {...common} />;
    case "graduation":
      return <GraduationCapIcon {...common} />;
    case "residence":
      return <ResidenceIcon {...common} />;
  }
}

export function AskClient({ statusSlot }: AskClientProps) {
  // Initial render must match SSR (empty session); localStorage is read after mount to
  // avoid hydration mismatches.
  const [lang, setLang] = useState<Lang>("fr");
  const [threads, setThreads] = useState<Thread[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [question, setQuestion] = useState("");
  // Pending explicit UI edits for the composer context (sidebar selects, location
  // picker, missing-context chips, reset). Written to the active thread's
  // `pendingUiEdits` too, sent as `ui_edits` on the next turn, cleared on 200.
  // An explicit `null` value clears the corresponding state field.
  const [pendingUiEdits, setPendingUiEdits] = useState<Record<string, unknown>>({});
  // Display value of the sidebar location picker only (the wire value is
  // `commune_code` inside pendingUiEdits / thread.state); rebuilt from
  // state+derived when switching threads.
  const [location, setLocation] = useState<CommuneOption | null>(null);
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
  const [accountModalOpen, setAccountModalOpen] = useState(false);
  const [quota, setQuota] = useState<QuotaState | null>(null);
  // True while the composer textarea is focused: the landing-only footer lines
  // hide on small/short viewports then, so the mobile keyboard does not lift
  // them up with the input.
  const [composerFocused, setComposerFocused] = useState(false);

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const threadEndRef = useRef<HTMLDivElement | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const t = COPY[lang];
  const activeThread = threads.find((th) => th.id === activeThreadId) ?? null;
  const activeTurnCount = activeThread?.turns.length ?? 0;
  const isBusy = activeThread?.turns.some((turn) => turn.status === "loading") ?? false;
  const trimmedLength = question.trim().length;
  // Optimistic view of the context the next turn will run with: last confirmed
  // `state` plus the pending `ui_edits` (sidebar controls render from this).
  const previewState = applyUiEditsPreview(activeThread?.state ?? emptyState(), pendingUiEdits);
  // Context filters differing from their default — surfaced as a count badge on
  // the collapsed CONTEXTE accordion so active filters stay discoverable.
  const activeContextCount = [
    previewState.profile.nationality_iso != null && previewState.profile.nationality_iso !== "",
    previewState.profile.current_permit != null && previewState.profile.current_permit !== "",
    previewState.frame?.stage != null && previewState.frame?.stage !== "",
    previewState.profile.commune_code != null && previewState.profile.commune_code !== "",
  ].filter(Boolean).length;
  // Sidebar select values, read from the preview state.
  const uiNationality = nationalityFromIso(previewState.profile.nationality_iso);
  const uiStage = (previewState.frame?.stage ?? "") as JourneyStage | "";
  const uiPermitType = (previewState.profile.current_permit ?? "") as PermitType | "";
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
        setPendingUiEdits({});
        setLocation(null);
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
  // z-20 header, would cover the navbar's hamburger on mobile. Adjusted during
  // render (the React-recommended pattern) instead of inside an effect.
  const [prevPathname, setPrevPathname] = useState(pathname);
  if (prevPathname !== pathname) {
    setPrevPathname(pathname);
    setSidebarOpen(false);
  }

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

  /** Fetch the read-only daily quota (`GET /api/quota`) so the UI knows the caller's tier
   *  and remaining questions immediately, without waiting for the first /ask call.
   *  Best effort: a failure leaves the last known quota untouched. */
  const loadQuota = useCallback(async () => {
    try {
      const res = await fetch("/api/quota", { cache: "no-store" });
      if (!res.ok) return;
      const data = (await res.json()) as {
        limit?: number;
        used?: number;
        remaining?: number;
        tier?: "anonymous" | "account";
      };
      if (typeof data.limit === "number" && typeof data.remaining === "number") {
        setQuota({
          limit: data.limit,
          used: typeof data.used === "number" ? data.used : null,
          remaining: data.remaining,
          tier: data.tier === "account" ? "account" : "anonymous",
        });
      }
    } catch {
      // Non-fatal: the quota pill simply keeps its last known value.
    }
  }, []);

  // Initial quota fetch on mount (also covers local dev without Supabase, where the
  // backend resolves the anonymous IP tier). Runs in a microtask, not in the effect
  // body, like the session restore below (setState-in-effect rule).
  useEffect(() => {
    queueMicrotask(() => {
      void loadQuota();
    });
  }, [loadQuota]);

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
      void loadQuota(); // the session decides the tier reported by /api/quota
    });
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((_event, session) => {
      setAccountEmail(session?.user.email ?? null);
      if (!session) setQuota(null); // signed out: the next /ask reports the anonymous quota
      void loadQuota(); // sign-in upgrades to the account tier, sign-out drops back
    });
    return () => {
      cancelled = true;
      subscription.unsubscribe();
    };
  }, [loadQuota]);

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

  /** Merge UI edits into the composer's pending edits AND the active thread's
   *  `pendingUiEdits` (so the dossier strip previews them immediately). A `null`
   *  value is kept — it is an explicit clear sent as `ui_edits` on the next turn. */
  function setPendingEdits(edits: Record<string, unknown>) {
    setPendingUiEdits((prev) => ({ ...prev, ...edits }));
    if (activeThread) {
      const threadId = activeThread.id;
      setThreads((prev) =>
        prev.map((th) =>
          th.id === threadId ? { ...th, pendingUiEdits: { ...th.pendingUiEdits, ...edits } } : th,
        ),
      );
    }
  }

  function startNewThread() {
    setActiveThreadId(null);
    setQuestion("");
    setInputError(null);
    // A fresh question starts from a blank slate: pending edits and the location
    // picker reset, so an old stage or a previously detected bilateral regime must
    // not bleed in.
    setPendingUiEdits({});
    setLocation(null);
    setSidebarOpen(false);
    window.setTimeout(() => {
      textareaRef.current?.focus();
      autoResize(textareaRef.current);
    }, 20);
  }

  function selectThread(thread: Thread) {
    setActiveThreadId(thread.id);
    setPendingUiEdits({ ...thread.pendingUiEdits });
    // Rebuild the location picker display from the thread's state + derived geo.
    const code = thread.state.profile.commune_code ?? null;
    setLocation(
      code
        ? {
            code,
            name: thread.derived?.commune_name ?? code,
            department: thread.derived?.department_code ?? "",
            postal_codes: [],
          }
        : null,
    );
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
    currentLang: Lang,
    targetThreadId: string | null,
    uiEdits: Record<string, unknown>,
    replaceTurnId?: string,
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

    // The conversation's authoritative state: sent with every turn (follow-ups
    // included) as `state` so the backend reduces this turn against the prior
    // profile + topic frame. `ui_edits` carries this turn's explicit UI edits.
    const threadState = existingThread?.state ?? emptyState();
    // Optimistic context of this turn (state + edits) for the turn's display chips.
    const turnPreview = applyUiEditsPreview(threadState, uiEdits);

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
      nationality: nationalityFromIso(turnPreview.profile.nationality_iso),
      stage: (turnPreview.frame?.stage ?? "") as JourneyStage | "",
      location,
      permitType: (turnPreview.profile.current_permit ?? "") as PermitType | "",
      lang: currentLang,
      status: "loading",
      uiEdits: { ...uiEdits },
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
            pendingUiEdits: { ...uiEdits },
            turns: nextTurns,
          };
        }),
      );
    } else {
      const newThread: Thread = {
        id: threadId,
        title: cleaned.length > 56 ? `${cleaned.slice(0, 56)}…` : cleaned,
        state: emptyState(),
        derived: null,
        pendingUiEdits: { ...uiEdits },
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
          // Omit the model when it equals the backend default (or is unresolved) so
          // the backend's own default applies, including after a backend-side change.
          ...(model && model !== defaultModel ? { model } : {}),
          ...(history.length > 0 ? { history } : {}),
          // Single source of truth: the previous turn's `state` plus this turn's
          // explicit `ui_edits` (flat legacy fields are no longer sent).
          state: threadState,
          ...(Object.keys(uiEdits).length > 0 ? { ui_edits: uiEdits } : {}),
        }),
      });

      if (response.status === 429) {
        const hint = formatRetryAfter(response.headers.get("retry-after"), currentLang);
        // The proxy copies the backend's quota counters onto the 429 too: keep the
        // pill accurate even on the refusal (remaining is typically 0 here).
        const remaining = Number.parseInt(response.headers.get("x-quota-remaining") ?? "", 10);
        const limit = Number.parseInt(response.headers.get("x-quota-limit") ?? "", 10);
        if (Number.isFinite(remaining) && Number.isFinite(limit) && limit > 0) {
          // Keep the tier reported by /api/quota; the 429 headers carry only counters.
          setQuota((prev) => ({ ...prev, limit, used: null, remaining }));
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
      if (response.status === 504) {
        // Proxy timeout: the backend is alive but the answer took too long.
        updateTurn({ status: "error", error: copy.errors.timeout });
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
        // Keep the tier reported by /api/quota; the /ask body carries only counters.
        setQuota((prev) => ({
          ...prev,
          limit: data.quota!.limit,
          used: typeof data.quota!.used === "number" ? data.quota!.used : null,
          remaining: data.quota!.remaining,
        }));
      }
      // Switch UI language to match the detected prompt language
      if (data.lang_detected !== false && data.lang !== lang) {
        setLang(data.lang);
      }
      // Atomically replace the thread's single-source-of-truth state with the
      // backend's merged `response.state` / `response.derived`, and clear the pending
      // UI edits (now confirmed server-side). Older backends that only return the
      // legacy `dossier` are migrated into a state on the fly.
      const nextState =
        data.state ?? (data.dossier ? stateFromLegacyDossier(data.dossier) : threadState);
      const nextDerived = data.derived ?? null;
      setThreads((prev) =>
        prev.map((th) =>
          th.id === threadId
            ? { ...th, state: nextState, derived: nextDerived, pendingUiEdits: {} }
            : th,
        ),
      );
      setPendingUiEdits({});
      updateTurn({
        status: "done",
        response: data,
        error: undefined,
        nationality: nationalityFromIso(nextState.profile.nationality_iso),
        stage: (nextState.frame?.stage ?? "") as JourneyStage | "",
        permitType: (nextState.profile.current_permit ?? "") as PermitType | "",
      });
    } catch {
      updateTurn({ status: "error", error: copy.errors.unreachable });
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isBusy) return;
    void runTurn(question, lang, activeThreadId, pendingUiEdits);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // IME composition (FR accents, CJK input methods) uses Enter to confirm a candidate:
    // never submit while composing.
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;
    if (event.key === "Enter" && !event.shiftKey && !isBusy) {
      event.preventDefault();
      if (trimmedLength >= 5) {
        void runTurn(question, lang, activeThreadId, pendingUiEdits);
      } else {
        setInputError(t.errors.tooShort);
      }
    }
  }

  function handlePickExample(example: StarterExample) {
    // The example's starter context becomes explicit `ui_edits` for the new thread.
    const edits: Record<string, unknown> = {};
    if (example.nationality && example.nationality !== "unknown") {
      edits.nationality_iso = NATIONALITY_ISO[example.nationality] ?? null;
    }
    if (example.stage) edits.stage = example.stage;
    setPendingUiEdits(edits);
    void runTurn(example.question, lang, null, edits);
  }

  function handleFollowUp(followUpQuestion: string) {
    if (isBusy || !activeThread) return;
    void runTurn(followUpQuestion, lang, activeThread.id, pendingUiEdits);
  }

  function handleRetry(turn: ThreadTurn) {
    if (isBusy || !activeThread) return;
    // Re-run with the same explicit UI edits the turn originally carried.
    void runTurn(turn.question, turn.lang, activeThread.id, turn.uiEdits ?? {}, turn.id);
  }

  /** Structured context collection (backend `missing_context`): replaces the turn in place
   *  by re-running the SAME question with the newly provided `ui_edits` — a clean re-run,
   *  not an intake-question answer sent back as user text. */
  function handleRerunWithContext(turn: ThreadTurn, patch: ContextPatch) {
    if (isBusy || !activeThread) return;
    setPendingEdits(patch.uiEdits);
    void runTurn(turn.question, turn.lang, activeThread.id, patch.uiEdits, turn.id);
  }

  /** Thumbs feedback on a turn's logged query (POST /feedback, optimistic — the first
   *  vote wins server-side; the local state records it for this visit). The backend
   *  requires the per-row HMAC `feedback_token` from the /ask response; a turn without
   *  one (e.g. persisted before the token existed) cannot vote, so we skip the request
   *  instead of sending a guaranteed 401. */
  function handleFeedback(turn: ThreadTurn, value: "up" | "down") {
    const queryLogId = turn.response?.query_log_id;
    const feedbackToken = turn.response?.feedback_token;
    if (!queryLogId || !feedbackToken || turn.feedback) return;
    setThreads((prev) =>
      prev.map((th) => ({
        ...th,
        turns: th.turns.map((t) => (t.id === turn.id ? { ...t, feedback: value } : t)),
      })),
    );
    fetch("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query_log_id: queryLogId,
        feedback: value,
        feedback_token: feedbackToken,
      }),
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

  /** "Reset dossier": start a new scenario. Choice (documented per Phase 4): the
   *  reset does NOT wipe `thread.state` locally — the backend response is the single
   *  source of truth — it writes an explicit `null` for every profile/frame field
   *  into `pendingUiEdits`. The next `/ask` turn clears them server-side, and the
   *  dossier strip hides the pills immediately through the optimistic preview. */
  function handleResetDossier() {
    if (!activeThread) return;
    const resetEdits: Record<string, unknown> = {
      nationality_iso: null,
      commune_code: null,
      current_permit: null,
      salary_gross: null,
      salary_period: null,
      salary_cadre: null,
      occupation: null,
      rome_code: null,
      employer_query: null,
      domain: null,
      subject_permit: null,
      stage: null,
      intent_topic: null,
      topic_summary_fr: null,
    };
    setPendingEdits(resetEdits);
    setLocation(null);
  }

  async function handleLocationChange(commune: CommuneOption | null, targetTurnId?: string) {
    setLocation(commune);
    // The wire value is the commune code in the pending ui_edits (null clears).
    setPendingEdits({ commune_code: commune?.code ?? null });
    if (!activeThread) return;
    const threadId = activeThread.id;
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
              setComposerFocused(true);
              // Fallback for browsers where the shell did not resize with the
              // keyboard: make sure the input itself is on screen immediately.
              e.currentTarget.scrollIntoView({ block: "nearest" });
            }}
            onBlur={() => setComposerFocused(false)}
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
                <ArrowUpIcon className="h-4 w-4" />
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
            <CloseIcon className="h-4 w-4" />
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
            <ChevronDownIcon
              className={`h-3.5 w-3.5 transition-transform duration-200 ${contextOpen ? "rotate-180" : ""}`}
            />
          </button>
          {contextOpen && (
            <div className="mt-1.5 flex flex-col gap-2.5 rounded-xl border border-black/[0.06] bg-white/60 p-2.5 dark:border-zinc-800/80 dark:bg-zinc-900/40">
              {/* Nationality */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.nationalityLabel}
                </span>
                <Select
                  value={uiNationality}
                  size="sm"
                  className="w-full"
                  ariaLabel={t.nationalityLabel}
                  options={NATIONALITY_ORDER.map((nat) => ({
                    value: nat,
                    label: t.nationalityOptions[nat],
                  }))}
                  onChange={(next) => {
                    const nat = next as Nationality;
                    // "unknown"/"other" carry no ISO code: clearing the ISO lets the
                    // backend re-derive the nationality label.
                    setPendingEdits({ nationality_iso: NATIONALITY_ISO[nat] ?? null });
                  }}
                />
              </div>

              {/* Permit type */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.permitTypeLabel}
                </span>
                <Select
                  value={uiPermitType}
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
                    // Empty selection clears the field (explicit null in ui_edits).
                    setPendingEdits({ current_permit: next || null });
                  }}
                />
              </div>

              {/* Journey stage */}
              <div className="flex flex-col gap-1">
                <span className="text-[10px] font-medium uppercase tracking-wide text-slate-500 dark:text-zinc-500">
                  {t.stageLabel}
                </span>
                <Select
                  value={uiStage}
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
                    // The stage lives in the topic frame; empty clears it (null).
                    setPendingEdits({ stage: next || null });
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
                <LockIcon className="h-3 w-3" />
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
                          (th.derived?.nationality_label &&
                            TREATY_LABELS.has(th.derived.nationality_label)) ||
                          (th.state.profile.nationality_iso != null &&
                            ["DZ", "TN", "MA"].includes(th.state.profile.nationality_iso))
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
                      <CloseIcon className="h-3.5 w-3.5" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {/* Sidebar Footer — account row (sign in / create account, or a full-width
            account button opening the self-service account dialog) above the
            Métriques + API status row. The local-storage privacy note lives as a
            tooltip on the lock icon next to HISTORIQUE. */}
        <div className="flex flex-col gap-2 border-t border-black/[0.06] p-3 dark:border-zinc-800/80">
          {SUPABASE_CONFIGURED &&
            (accountEmail ? (
            <button
              type="button"
              onClick={() => setAccountModalOpen(true)}
              title={accountEmail}
              className="flex w-full items-center gap-2 rounded-xl border border-black/[0.07] bg-white/80 px-3 py-2 text-left transition-all hover:bg-white hover:shadow-sm dark:border-zinc-800 dark:bg-zinc-900 dark:hover:bg-zinc-800"
            >
              <UserIcon className="h-3.5 w-3.5 shrink-0 text-[#5F6368] dark:text-zinc-400" />
              <span className="min-w-0 flex-1 truncate text-xs font-medium text-[#1F1F1F] dark:text-zinc-200">
                {accountEmail}
              </span>
              <span className="shrink-0 rounded-full bg-[#D3E3FD] px-1.5 py-0.5 text-[10px] font-semibold text-[#1E40AF] dark:bg-[#1A56DB]/20 dark:text-[#8AB4F8]">
                {quota && quota.limit > 0 ? t.account.quotaPerDay(quota.limit) : t.account.freePill}
              </span>
              <ChevronRightIcon className="h-3 w-3 shrink-0 text-[#5F6368] dark:text-zinc-500" />
            </button>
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
            <ChartLineIcon className="h-3.5 w-3.5" />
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
              <MenuIcon className="h-4 w-4" />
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
            <div className="relative z-20 shrink-0 px-4 pt-2 pb-[calc(env(safe-area-inset-bottom)+0.75rem)] sm:px-6 sm:pb-3">
              <div
                className="pointer-events-none absolute inset-x-0 bottom-0 h-28 bg-gradient-to-t from-background via-background/85 to-transparent"
                aria-hidden="true"
              />
              <div className="relative mx-auto flex w-full max-w-3xl flex-col gap-1.5">
                {quotaPill}
                {renderComposer("hero")}
                {/* Landing-only notices (AGENTS.md rules 5 & 7): the 30-day
                    retention notice and the Licence Ouverte 2.0 attribution stay
                    attached under the composer on the empty state. While the
                    landing textarea is focused they hide on small screens and on
                    very short viewports (mobile keyboard open) so the keyboard
                    does not lift them up; desktop and unfocused mobile keep
                    them visible. */}
                <p
                  className={`text-center text-[11px] text-[#5F6368] dark:text-zinc-500 ${
                    composerFocused ? "max-sm:hidden [@media(max-height:520px)]:hidden" : ""
                  }`}
                >
                  {t.privacyNotice}
                </p>
                <p
                  className={`text-center text-[11px] text-[#5F6368] dark:text-zinc-500 ${
                    composerFocused ? "max-sm:hidden [@media(max-height:520px)]:hidden" : ""
                  }`}
                >
                  {t.licenceFooter}
                </p>
              </div>
            </div>
          </>
        ) : (
          /* Active Multi-Turn Thread View */
          <>
            <main className="mx-auto flex w-full max-w-3xl min-h-0 flex-1 flex-col gap-8 overflow-y-auto px-4 pt-8 pb-6 sm:px-6">
              <DossierStrip
                lang={lang}
                state={activeThread.state}
                derived={activeThread.derived}
                pendingUiEdits={activeThread.pendingUiEdits}
                onReset={handleResetDossier}
              />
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
                not a full-width strip. Kept minimal (quota pill + input + send)
                so the reading/scrolling window stays as tall as possible; the
                retention and licence notices live on the landing view only.
                Compact bottom padding folds in the mobile safe-area inset. */}
            <div className="relative z-20 shrink-0 px-4 pt-2 pb-[calc(env(safe-area-inset-bottom)+0.5rem)] sm:px-6 sm:pb-3">
              <div
                className="pointer-events-none absolute inset-x-0 bottom-0 h-28 bg-gradient-to-t from-background via-background/85 to-transparent"
                aria-hidden="true"
              />
              <div className="relative mx-auto flex w-full max-w-3xl flex-col gap-1.5">
                {quotaPill}
                {renderComposer("docked")}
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

      {/* Self-service account dialog (quota, password change, deletion, sign-out) */}
      {accountEmail && (
        <AccountModal
          lang={lang}
          open={accountModalOpen}
          email={accountEmail}
          quota={quota}
          onClose={() => setAccountModalOpen(false)}
          onSignOut={handleSignOut}
        />
      )}
    </div>
  );
}
