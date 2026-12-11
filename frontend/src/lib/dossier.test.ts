/** Unit tests for the Dossier round-trip helpers (`src/lib/dossier.ts`).
 *  Run with the Node built-in runner (no extra test dependency): `npm test`.
 *  Salary fixtures use an obviously fake value — never a statutory/SMIC figure
 *  (AGENTS.md rule 6).
 */
import test from "node:test";
import assert from "node:assert/strict";

import {
  dossierEntries,
  isEmptyDossier,
  mergeDossier,
  withDossier,
  type Dossier,
} from "./dossier.ts";

test("dossier is sent on follow-up turns, omitted on a blank first turn", () => {
  // First turn of a conversation: no dossier yet -> the payload is unchanged.
  const firstTurn = withDossier({ question: "q1" }, null);
  assert.equal("dossier" in firstTurn, false);

  // The turn-1 response carries a dossier; the follow-up body must include it.
  const afterTurn1 = mergeDossier(null, { nationality: "algerian", regime_id: "algerian_1968" });
  assert.ok(afterTurn1);
  const followUp = withDossier({ question: "q2", history: [{ question: "q1", answer: "a1" }] }, afterTurn1);
  assert.deepEqual(followUp.dossier, { nationality: "algerian", regime_id: "algerian_1968" });
});

test("response.dossier updates stored state without clobbering partial follow-ups", () => {
  const afterTurn1 = mergeDossier(null, { nationality: "tunisian", permit: "student" });
  // Follow-up response only adds a city: the turn-1 facts must survive the merge.
  const afterTurn2 = mergeDossier(afterTurn1, { city: "75056" });
  assert.deepEqual(afterTurn2, { nationality: "tunisian", permit: "student", city: "75056" });
  // A response with no dossier at all leaves the state untouched.
  assert.deepEqual(mergeDossier(afterTurn2, null), afterTurn2);
  assert.deepEqual(mergeDossier(afterTurn2, undefined), afterTurn2);
  // Empty-string updates never clobber a known fact (backend Dossier.merged parity).
  assert.deepEqual(mergeDossier(afterTurn2, { nationality: "" }), afterTurn2);
});

test("mergeDossier returns null when nothing is known", () => {
  assert.equal(mergeDossier(null, null), null);
  assert.equal(mergeDossier(null, {}), null);
  assert.equal(mergeDossier({}, { occupation: "" }), null);
  assert.equal(isEmptyDossier(mergeDossier(null, null)), true);
});

test("reset clears the dossier so a new scenario starts blank", () => {
  const state: Dossier = { nationality: "moroccan", salary_eur: 424242 };
  assert.equal(isEmptyDossier(state), false);
  const reset: Dossier | null = null; // what the "Reset dossier" action stores
  assert.equal(isEmptyDossier(reset), true);
  // After a reset the next request omits `dossier` again...
  const body = withDossier({ question: "brand new scenario" }, reset);
  assert.equal("dossier" in body, false);
  // ...and the next response rebuilds the dossier from scratch.
  assert.deepEqual(mergeDossier(reset, { permit: "employee" }), { permit: "employee" });
});

test("dossierEntries lists only non-empty fields, in stable order, for the summary strip", () => {
  const entries = dossierEntries({
    nationality: "other",
    regime_id: null,
    permit: "employee",
    journey_stage: "",
    city: "69001",
    salary_eur: 424242,
  });
  assert.deepEqual(
    entries.map((e) => e.field),
    ["nationality", "permit", "city", "salary_eur"],
  );
  assert.equal(entries.find((e) => e.field === "salary_eur")?.value, 424242);
  assert.deepEqual(dossierEntries(null), []);
});
