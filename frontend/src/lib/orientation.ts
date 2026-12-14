const PAREN_RE = /\(([^()]{4,160})\)/g;
const LEADING_EXAMPLE_RE =
  /^(?:par exemple|ex\.|ex\b|notamment|comme|soit|e\.g\.?|for example|such as)(?:\s*:\s*|\s+)/i;
const CHOICE_SEPARATOR_RE = /(?:\s*,\s*(?:ou|or)\s+|\s+(?:ou|or)\s+|\s*,\s*|\s*\/\s*)/i;
const LIST_SIGNAL_RE = /(?:\b(?:ou|or)\b|\/|,(?:[^,]*,)+)/i;
const TRAILING_NOISE_RE = /^(?:etc\.?|…|\.\.\.|autres?|other)$/i;

function capitalizeFirst(value: string): string {
  if (!value) return value;
  return value.charAt(0).toUpperCase() + value.slice(1);
}

/**
 * Extract 2 to 5 clickable quick-reply choices from a parenthetical option list in a
 * clarifying question, e.g. "(commerce, artisanat ou profession libérale)" ->
 * ["Commerce", "Artisanat", "Profession libérale"].
 */
export function extractClarifyChoices(question: string): string[] {
  const matches = Array.from(question.matchAll(PAREN_RE));
  for (let idx = matches.length - 1; idx >= 0; idx -= 1) {
    const raw = matches[idx]?.[1]?.trim() ?? "";
    const cleaned = raw.replace(LEADING_EXAMPLE_RE, "").trim();
    if (!cleaned || !LIST_SIGNAL_RE.test(cleaned)) continue;

    const parts = cleaned
      .split(CHOICE_SEPARATOR_RE)
      .map((item) => item.trim().replace(/[.;:?]+$/, "").trim())
      .filter((item) => item.length > 0 && !TRAILING_NOISE_RE.test(item));

    if (parts.length < 2 || parts.length > 5) continue;
    if (parts.some((item) => item.length < 2 || item.length > 48 || item.split(/\s+/).length > 6)) {
      continue;
    }

    const seen = new Set<string>();
    const choices: string[] = [];
    for (const item of parts) {
      const key = item.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      choices.push(capitalizeFirst(item));
    }
    if (choices.length >= 2) return choices;
  }
  return [];
}

/**
 * Format a quick-reply from the orientation panel so short answers (e.g. "CDI",
 * "Commerce", "M2") satisfy the backend's 5-char minimum and preserve language signals.
 */
export function formatClarifyReply(
  rawInput: string,
  prefix: string,
  alwaysPrefix = false,
): string | null {
  const trimmed = rawInput.trim();
  if (!trimmed) return null;
  if (alwaysPrefix || trimmed.length < 12 || !trimmed.includes(" ")) {
    return `${prefix} ${trimmed}`;
  }
  return trimmed;
}

function foldForMatch(value: string): string {
  return value
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

/**
 * True when extracted parenthetical clarify options overlap with structured missing-context
 * pills (e.g. "Carte pluriannuelle salarié", "Étudiant", "Vie privée et familiale" vs the
 * canonical permit-type pills). Used to suppress duplicate chip rows in OrientationPanel.
 */
export function choicesOverlapStructuredOptions(
  choices: string[],
  structuredLabels: string[],
): boolean {
  if (choices.length === 0 || structuredLabels.length === 0) return false;
  const normStructured = structuredLabels.map(foldForMatch).filter((s) => s.length >= 4);
  for (const choice of choices) {
    const normChoice = foldForMatch(choice);
    if (normChoice.length < 4) continue;
    for (const label of normStructured) {
      if (normChoice === label || normChoice.includes(label) || label.includes(normChoice)) {
        return true;
      }
    }
  }
  return false;
}
