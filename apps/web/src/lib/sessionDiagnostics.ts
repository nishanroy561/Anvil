import type { SessionReplay } from "./types";

// Mirror compute_session_coherence in apps/worker/anvil_worker/drift.py.
// The replay endpoint currently returns raw turns without the worker breakdown.
const textKeys = [
  "text", "content", "message", "messages", "query", "prompt", "question",
  "answer", "response", "output", "input", "body",
];
const stopwords = new Set(
  ("an and are as at be by can could did do does for from had has have if in is it its me my " +
    "no not of on or our so that the this to was we were what when where which who will with would you your").split(" "),
);
const wordPattern = new RegExp("[\\p{L}\\p{N}]+", "gu");
const identifier = /\b(?:[A-Za-z]+[-_#/][A-Za-z0-9_-]+|[A-Za-z]+\d+[A-Za-z0-9_-]*|\d+[A-Za-z][A-Za-z0-9_-]*|[a-z]+[A-Z][A-Za-z0-9]*|\d{3,})\b/g;
const correction = new RegExp(
  "\\b(?:no,?\\s+i\\s+(?:meant|asked|said)|i\\s+(?:meant|already\\s+asked|still\\s+need)" +
  "|try\\s+again|please\\s+repeat|repeat\\s+that|wrong\\s+(?:answer|result|format|one)" +
  "|still\\s+(?:wrong|broken|missing|failing|incorrect)|not\\s+what\\s+i\\s+(?:asked|meant|wanted)" +
  "|that(?:'s|\\s+is)\\s+(?:wrong|incorrect|not\\s+(?:right|what))" +
  "|you\\s+(?:forgot|missed|ignored|misunderstood))\\b",
);

// UI heuristic: flag transitions retaining less than half the weighted context.
const LOW_CLOSURE = 0.5;

function extractText(value: unknown, depth = 0): string {
  if (depth > 4 || value == null) return "";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    return value.map((part) => extractText(part, depth + 1)).filter(Boolean).join(" ");
  }
  if (typeof value === "object") {
    for (const key of textKeys) {
      const text = extractText((value as Record<string, unknown>)[key], depth + 1);
      if (text) return text;
    }
  }
  return "";
}

function features(value: unknown) {
  const raw = extractText(value).trim();
  const text = raw.toLowerCase();
  const words = new Set((text.match(wordPattern) ?? []).filter(
    (word) => !stopwords.has(word) && (word.length > 1 || /^\d$/.test(word)),
  ));
  const ids = new Set((raw.match(identifier) ?? []).map((id) => id.toLowerCase()));
  return { text, words, ids };
}

type Features = ReturnType<typeof features>;

function shared(a: Set<string>, b: Set<string>) {
  return Array.from(a).filter((word) => b.has(word)).length;
}

function repeats(input: Features, past: Features) {
  if (input.text && input.text === past.text) return true;
  if (input.words.size < 2) return false;
  const common = shared(input.words, past.words);
  return common / (input.words.size + past.words.size - common) >= 0.75;
}

function lowClosure(input: Features, previous: Features) {
  if (!previous.words.size && !previous.ids.size) return false;
  if (!input.words.size && !input.ids.size) return false;
  const lexical = input.words.size && shared(input.words, previous.words) / input.words.size;
  if (!input.ids.size) return lexical < LOW_CLOSURE;
  const ids = shared(input.ids, previous.ids) / input.ids.size;
  return (input.words.size ? 0.6 * lexical + 0.4 * ids : ids) < LOW_CLOSURE;
}

export function sessionDiagnostics(turns: SessionReplay["turns"]) {
  const recent: Features[] = [];
  return turns.map((turn, index) => {
    const input = features(turn.input);
    const previous = turns[index - 1];
    const reask = index > 0 && (correction.test(input.text) || recent.some((past) => repeats(input, past)));
    recent.push(input);
    if (recent.length > 2) recent.shift();

    return {
      reask,
      lowClosure: index > 0 && lowClosure(input, features(previous.output)),
      cascade: turn.status === "error" && previous?.status === "error",
    };
  });
}
