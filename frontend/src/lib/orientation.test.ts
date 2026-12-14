import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { choicesOverlapStructuredOptions, extractClarifyChoices, formatClarifyReply } from "./orientation.ts";

describe("extractClarifyChoices", () => {
  it("extracts French parenthetical options joined with ou", () => {
    assert.deepEqual(
      extractClarifyChoices(
        "Quelle activité non salariée envisagez-vous exactement (commerce, artisanat ou profession libérale) ?",
      ),
      ["Commerce", "Artisanat", "Profession libérale"],
    );
  });

  it("extracts English parenthetical options with Oxford comma", () => {
    assert.deepEqual(
      extractClarifyChoices(
        "Which non-salaried activity are you considering (commercial, craft, or liberal profession)?",
      ),
      ["Commercial", "Craft", "Liberal profession"],
    );
  });

  it("strips leading example prefixes and trailing etc", () => {
    assert.deepEqual(
      extractClarifyChoices(
        "Quel est votre métier (par exemple : ingénieur, infirmier, cuisinier, etc.) ?",
      ),
      ["Ingénieur", "Infirmier", "Cuisinier"],
    );
  });

  it("extracts comma-only 3-item lists and preserves words starting with ex/comme", () => {
    assert.deepEqual(
      extractClarifyChoices(
        "Quelle activité non salariée envisagez-vous exactement (commerçant, artisan, profession libérale) ?",
      ),
      ["Commerçant", "Artisan", "Profession libérale"],
    );
    assert.deepEqual(
      extractClarifyChoices(
        "Quel justificatif avez-vous (expérience professionnelle ou diplôme) ?",
      ),
      ["Expérience professionnelle", "Diplôme"],
    );
  });

  it("extracts binary choices separated by ou/or", () => {
    assert.deepEqual(
      extractClarifyChoices("Quel type de contrat avez-vous (CDI ou CDD) ?"),
      ["CDI", "CDD"],
    );
  });

  it("ignores non-choice parenthetical clarifications", () => {
    assert.deepEqual(
      extractClarifyChoices("Avez-vous déjà déposé votre dossier (en ligne sur l'ANEF) ?"),
      [],
    );
    assert.deepEqual(
      extractClarifyChoices(
        "Quelle est votre rémunération mensuelle brute (en euros, hors primes exceptionnelles) ?",
      ),
      [],
    );
  });
});

describe("formatClarifyReply", () => {
  it("prefixes short or single-word replies so backend min_length and lang detection pass", () => {
    assert.equal(formatClarifyReply("CDI", "Précision :"), "Précision : CDI");
    assert.equal(formatClarifyReply("Commerce", "Précision :"), "Précision : Commerce");
    assert.equal(formatClarifyReply("  ", "Précision :"), null);
  });

  it("keeps full multi-word sentences verbatim unless alwaysPrefix is set", () => {
    assert.equal(
      formatClarifyReply("Je souhaite créer une activité de conseil informatique", "Précision :"),
      "Je souhaite créer une activité de conseil informatique",
    );
    assert.equal(
      formatClarifyReply("Algérienne (Accord 1968)", "Précision :", true),
      "Précision : Algérienne (Accord 1968)",
    );
  });
});

describe("choicesOverlapStructuredOptions", () => {
  it("detects overlap between extracted clarify permit options and structured permit pills", () => {
    assert.equal(
      choicesOverlapStructuredOptions(
        ["Carte pluriannuelle salarié", "Étudiant", "Vie privée et familiale"],
        ["Étudiant", "Salarié", "Pluriannuel", "Visiteur", "Vie privée et familiale", "Récépissé"],
      ),
      true,
    );
  });

  it("returns false for orthogonal clarify options like business activity vs nationality", () => {
    assert.equal(
      choicesOverlapStructuredOptions(
        ["Commerce", "Artisanat", "Profession libérale"],
        ["Algérienne (Accord 1968)", "Tunisienne (Accord 1988)", "Marocaine (Accord 1987)"],
      ),
      false,
    );
  });
});
