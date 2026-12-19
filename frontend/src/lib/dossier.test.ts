/** Unit tests for the Dossier round-trip helpers and the Phase-4 conversation-state
 *  helpers (`src/lib/dossier.ts`).
 *  Run with the Node built-in runner (no extra test dependency): `npm test`.
 *  Salary fixtures use an obviously fake value — never a statutory/SMIC figure
 *  (AGENTS.md rule 6).
 */
import test from "node:test";
import assert from "node:assert/strict";

import {
  applyUiEditsPreview,
  buildStatePills,
  dossierEntries,
  emptyState,
  isEmptyDossier,
  isEmptyState,
  mergeDossier,
  stateFromLegacyDossier,
  stateFromLegacyThread,
  withDossier,
  type ConversationState,
  type DerivedProfile,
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

// ---------------------------------------------------------------------------
// Phase 4: ConversationState / DerivedProfile helpers.
// ---------------------------------------------------------------------------

test("emptyState is blank and isEmptyState recognises blank vs known states", () => {
  const blank = emptyState();
  assert.deepEqual(blank, { profile: {}, frame: null });
  assert.equal(isEmptyState(blank), true);
  assert.equal(isEmptyState(null), true);
  assert.equal(isEmptyState({ profile: { nationality_iso: null }, frame: null }), true);
  assert.equal(isEmptyState({ profile: { commune_code: "75056" }, frame: null }), false);
  assert.equal(isEmptyState({ profile: {}, frame: { stage: "renewing" } }), false);
});

test("applyUiEditsPreview sets fields, and explicit null clears them", () => {
  const state: ConversationState = {
    profile: { nationality_iso: "DZ", commune_code: "75056", salary_gross: 424242 },
    frame: { stage: "renewing" },
  };
  // A pending edit overwrites for the optimistic render.
  const preview = applyUiEditsPreview(state, {
    current_permit: "student",
    stage: "working",
    nationality_iso: "TN",
  });
  assert.equal(preview.profile.current_permit, "student");
  assert.equal(preview.profile.nationality_iso, "TN");
  assert.equal(preview.profile.commune_code, "75056"); // untouched fields survive
  assert.equal(preview.frame?.stage, "working");
  // Explicit null clears the field (backend ui_edits none_clears semantics).
  const cleared = applyUiEditsPreview(state, { nationality_iso: null, stage: null });
  assert.equal(cleared.profile.nationality_iso, null);
  assert.equal(cleared.frame?.stage, null);
  // A frame edit on a frameless state creates the frame.
  const framed = applyUiEditsPreview(emptyState(), { stage: "arriving" });
  assert.deepEqual(framed.frame, { stage: "arriving" });
  // Unknown keys (location_query, job_query) are not previewed.
  const raw = applyUiEditsPreview(emptyState(), { location_query: "Lyon" });
  assert.deepEqual(raw, { profile: {}, frame: null });
  // The input state is not mutated.
  assert.equal(state.profile.nationality_iso, "DZ");
  assert.equal(state.frame?.stage, "renewing");
});

test("stateFromLegacyDossier migrates the v1 dossier mapping", () => {
  const state = stateFromLegacyDossier({
    nationality: "algerian",
    regime_id: "algerian_1968", // derived server-side: dropped
    permit: "employee",
    journey_stage: "working",
    city: "69001",
    department: "69", // derived server-side: dropped
    occupation: "Boulanger",
    salary_eur: 424242,
  });
  assert.deepEqual(state, {
    profile: {
      nationality_iso: "DZ",
      current_permit: "employee",
      commune_code: "69001",
      occupation: "Boulanger",
      salary_gross: 424242,
    },
    frame: { stage: "working" },
  });
  // Non-treaty / unknown nationalities carry no ISO code.
  assert.deepEqual(stateFromLegacyDossier({ nationality: "other" }).profile, {});
  assert.deepEqual(stateFromLegacyDossier(null), { profile: {}, frame: null });
  assert.deepEqual(stateFromLegacyDossier({}), { profile: {}, frame: null });
});

test("stateFromLegacyThread migrates a v1 persisted thread (flat fields over dossier)", () => {
  const state = stateFromLegacyThread({
    nationality: "moroccan",
    stage: "job_offer",
    permitType: "student",
    location: { code: "75056" },
    dossier: { nationality: "moroccan", permit: "employee", city: "69001", salary_eur: 424242 },
  });
  // Flat UI selections win over the legacy dossier values.
  assert.deepEqual(state, {
    profile: {
      nationality_iso: "MA",
      current_permit: "student",
      commune_code: "75056",
      salary_gross: 424242,
    },
    frame: { stage: "job_offer" },
  });
  // A v1 thread without any context migrates to a blank state.
  assert.deepEqual(stateFromLegacyThread({ nationality: "unknown" }), emptyState());
});

test("buildStatePills lists known facts in stable order, using derived geo/labels", () => {
  const derived: DerivedProfile = {
    nationality_label: "algerian",
    profile_regime_id: "algerian_1968",
    effective_regime_id: "algerian_1968",
    commune_name: "Paris",
    department_code: "75",
    region_code: "11",
  };
  const state: ConversationState = {
    profile: {
      nationality_iso: "DZ",
      commune_code: "75056",
      current_permit: "employee",
      salary_gross: 424242,
    },
    frame: { stage: "job_offer" },
  };
  const pills = buildStatePills(state, derived);
  assert.deepEqual(
    pills.map((p) => p.key),
    ["nationality", "regime", "permit", "stage", "city", "salary"],
  );
  assert.equal(pills.find((p) => p.key === "nationality")?.value, "algerian");
  assert.equal(pills.find((p) => p.key === "city")?.value, "Paris · 75 · 11");
  assert.equal(pills.find((p) => p.key === "salary")?.value, 424242);
  // Blank state -> no pills; "general" regime and "unknown" nationality are hidden.
  assert.deepEqual(buildStatePills(emptyState(), null), []);
  assert.deepEqual(
    buildStatePills(emptyState(), {
      nationality_label: "unknown",
      profile_regime_id: "general",
      effective_regime_id: "general",
    }),
    [],
  );
  // A pending nationality edit previews through the ISO code even before the server
  // recomputes `derived`.
  const preview = buildStatePills(
    applyUiEditsPreview(emptyState(), { nationality_iso: "TN" }),
    null,
  );
  assert.deepEqual(preview, [{ key: "nationality", value: "tunisian" }]);
});


test("buildStatePills classifies Swiss and EU/EEA ISO codes as eu_eea instead of other", () => {
  const chState: ConversationState = { profile: { nationality_iso: "CH" }, frame: null };
  const chDerived: DerivedProfile = {
    nationality_label: "eu_eea",
    profile_regime_id: "eu_eea_swiss",
    effective_regime_id: "eu_eea_swiss",
  };
  assert.deepEqual(buildStatePills(chState, chDerived), [
    { key: "nationality", value: "eu_eea" },
    { key: "regime", value: "eu_eea_swiss" },
  ]);
  assert.deepEqual(
    buildStatePills({ profile: { regime_override: "eu_eea_swiss" }, frame: null }, null),
    [
      { key: "nationality", value: "eu_eea" },
      { key: "regime", value: "eu_eea_swiss" },
    ],
  );
  // Comparative focus on Morocco does not corrupt the sticky Algerian dossier bar.
  const compState: ConversationState = {
    profile: { nationality_iso: "DZ" },
    frame: { subject_nationality_iso: "MA" },
  };
  const compDerived: DerivedProfile = {
    nationality_label: "algerian",
    profile_regime_id: "moroccan_1987",
    effective_regime_id: "moroccan_1987",
  };
  assert.deepEqual(buildStatePills(compState, compDerived), [
    { key: "nationality", value: "algerian" },
    { key: "regime", value: "algerian_1968" },
  ]);
});

test("buildStatePills surfaces occupation and pending city names immediately", () => {
  const state: ConversationState = {
    profile: {
      commune_code: "69123",
      occupation: "Ingénieur logiciel",
    },
    frame: { stage: "job_offer" },
  };
  const pills = buildStatePills(state, null, {
    code: "69123",
    name: "Lyon",
    department: "69",
  });
  assert.deepEqual(pills, [
    { key: "stage", value: "job_offer" },
    { key: "city", value: "Lyon · 69" },
    { key: "occupation", value: "Ingénieur logiciel" },
  ]);
});
