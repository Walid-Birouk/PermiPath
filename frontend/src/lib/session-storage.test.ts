import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { sanitizeThreadsForStorage } from "./session-storage.ts";

describe("sanitizeThreadsForStorage", () => {
  it("drops loading turns and strips transient streamStage/streamBrief from completed turns", () => {
    const input = [
      {
        id: "th-1",
        title: "Renouvellement",
        turns: [
          {
            id: "t-1",
            status: "done",
            question: "Comment renouveler ?",
            streamStage: { step: "verifying" },
            streamBrief: { brief: { summary: "tmp" } },
          },
          {
            id: "t-2",
            status: "loading",
            question: "En cours...",
            streamStage: { step: "retrieving" },
            streamBrief: { brief: { summary: "in-flight" } },
          },
          {
            id: "t-3",
            status: "error",
            question: "Erreur",
            error: "timeout",
            streamStage: { step: "drafting" },
          },
        ],
      },
    ];

    const out = sanitizeThreadsForStorage(input);
    assert.equal(out.length, 1);
    assert.deepEqual(
      out[0].turns.map((t) => t.id),
      ["t-1", "t-3"],
    );
    assert.equal("streamStage" in out[0].turns[0], false);
    assert.equal("streamBrief" in out[0].turns[0], false);
    assert.equal("streamStage" in out[0].turns[1], false);
    // Input objects are not mutated.
    assert.ok(input[0].turns[0].streamStage);
  });

  it("keeps a brand-new thread with only a loading turn as an empty turns array (matching reload migration)", () => {
    const input = [
      {
        id: "th-new",
        title: "Nouvelle question",
        turns: [
          {
            id: "t-1",
            status: "loading",
            streamStage: { step: "routing" },
          },
        ],
      },
    ];

    const out = sanitizeThreadsForStorage(input);
    assert.equal(out.length, 1);
    assert.equal(out[0].id, "th-new");
    assert.deepEqual(out[0].turns, []);
  });

  it("produces identical JSON across mid-stream SSE updates so redundant writes are skipped", () => {
    const stage1 = [
      {
        id: "th-1",
        turns: [
          { id: "t-1", status: "done", question: "Q1" },
          { id: "t-2", status: "loading", streamStage: { step: "routing" } },
        ],
      },
    ];
    const stage2 = [
      {
        id: "th-1",
        turns: [
          { id: "t-1", status: "done", question: "Q1" },
          {
            id: "t-2",
            status: "loading",
            streamStage: { step: "drafting" },
            streamBrief: { sources: [1, 2] },
          },
        ],
      },
    ];

    assert.equal(
      JSON.stringify(sanitizeThreadsForStorage(stage1)),
      JSON.stringify(sanitizeThreadsForStorage(stage2)),
    );
  });
});
