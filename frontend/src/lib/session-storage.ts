/**
 * Helpers for serializing browser-local thread history into `localStorage`.
 *
 * Strips transient SSE streaming fields (`streamStage`, `streamBrief`) and omits in-flight
 * `status === "loading"` turns (matching `migratePersistedThread` on reload) so mid-stream
 * stage/brief frames do not trigger redundant `localStorage` writes or bloat persisted JSON.
 */

export interface PersistableTurnLike {
  status: string;
  streamStage?: unknown;
  streamBrief?: unknown;
}

export interface PersistableThreadLike<TTurn extends PersistableTurnLike = PersistableTurnLike> {
  turns: TTurn[];
}

export function sanitizeThreadsForStorage<
  TTurn extends PersistableTurnLike,
  TThread extends PersistableThreadLike<TTurn>,
>(threads: readonly TThread[]): TThread[] {
  return threads.map((thread) => ({
    ...thread,
    turns: thread.turns
      .filter((turn) => Boolean(turn) && turn.status !== "loading")
      .map((turn) => {
        const cleaned = { ...turn };
        delete cleaned.streamStage;
        delete cleaned.streamBrief;
        return cleaned;
      }),
  }));
}
