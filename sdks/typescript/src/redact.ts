/**
 * Composable redaction helpers for `@anvil/sdk` (ADR-0013).
 *
 * Every helper operates on shallow/deep copies rather than mutating host
 * objects, guards against circular references and unexpected values, and never
 * throws into host code.
 */

import { Span, Trace, type RedactHook } from "./wire.js";

const DEFAULT_REPLACEMENT = "[REDACTED]";

const EMAIL_RE = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g;
const BEARER_RE = /\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}/gi;
const API_KEY_RE = /\b(?:ak|sk|pk)_[A-Za-z0-9_-]{8,}\b|\bsk-[A-Za-z0-9_-]{8,}\b/g;
const CARD_CANDIDATE_RE = /(?<!\d)(?:\d[ -]?){13,19}(?!\d)/g;

export interface PiiRedactorOptions {
  /** Replacement text for masked matches. Defaults to `"[REDACTED]"`. */
  replacement?: string;
  /** Mask email addresses. Defaults to `true`. */
  emails?: boolean;
  /** Mask Bearer tokens and API keys (`ak_...`, `sk-...`, `sk_...`, `pk_...`). Defaults to `true`. */
  tokens?: boolean;
  /** Mask Luhn-valid credit card numbers (13-19 digits). Defaults to `true`. */
  creditCards?: boolean;
  /** Additional regex patterns to mask in string values. */
  patterns?: RegExp[];
}

function isPlainObject(value: object): value is Record<string, unknown> {
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function cloneContainer<T extends Trace | Span>(obj: T, fields: Partial<T>): T {
  const clone = Object.create(Object.getPrototypeOf(obj)) as T;
  return Object.assign(clone, obj, fields);
}

function mapValues(
  value: unknown,
  keySet: Set<string> | null,
  scrubString: ((text: string) => string) | null,
  replacement: string,
  ancestors: Set<object>,
): unknown {
  if (typeof value === "string") {
    return scrubString ? scrubString(value) : value;
  }
  if (value === null || typeof value !== "object") {
    return value;
  }
  if (ancestors.has(value)) {
    return "[Circular]";
  }
  if (Array.isArray(value)) {
    ancestors.add(value);
    try {
      return value.map((item) => mapValues(item, keySet, scrubString, replacement, ancestors));
    } finally {
      ancestors.delete(value);
    }
  }
  if (!isPlainObject(value)) {
    return value;
  }
  ancestors.add(value);
  try {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value)) {
      if (keySet && keySet.has(k.toLowerCase())) {
        out[k] = replacement;
      } else {
        out[k] = mapValues(v, keySet, scrubString, replacement, ancestors);
      }
    }
    return out;
  } finally {
    ancestors.delete(value);
  }
}

function scrubRecord(
  record: Record<string, unknown>,
  keySet: Set<string> | null,
  scrubString: ((text: string) => string) | null,
  replacement: string,
): Record<string, unknown> {
  return mapValues(record, keySet, scrubString, replacement, new Set()) as Record<string, unknown>;
}

function scrubObject(
  obj: Trace | Span,
  keySet: Set<string> | null,
  scrubString: ((text: string) => string) | null,
  replacement: string,
): Trace | Span {
  if (obj instanceof Trace) {
    return cloneContainer(obj, {
      input: mapValues(obj.input, keySet, scrubString, replacement, new Set()),
      output: mapValues(obj.output, keySet, scrubString, replacement, new Set()),
      metadata: scrubRecord(obj.metadata, keySet, scrubString, replacement),
      userRef: obj.userRef !== null && scrubString ? scrubString(obj.userRef) : obj.userRef,
      spans: obj.spans,
    });
  }
  return cloneContainer(obj, {
    input: mapValues(obj.input, keySet, scrubString, replacement, new Set()),
    output: mapValues(obj.output, keySet, scrubString, replacement, new Set()),
    attributes: scrubRecord(obj.attributes, keySet, scrubString, replacement),
    error: obj.error !== null && scrubString ? scrubString(obj.error) : obj.error,
  });
}

function passesLuhn(candidate: string): boolean {
  const digits = candidate.replace(/\D/g, "");
  if (digits.length < 13 || digits.length > 19) return false;
  let sum = 0;
  let double = false;
  for (let i = digits.length - 1; i >= 0; i -= 1) {
    let d = digits.charCodeAt(i) - 48;
    if (double) {
      d *= 2;
      if (d > 9) d -= 9;
    }
    sum += d;
    double = !double;
  }
  return sum % 10 === 0;
}

function cloneGlobalRegex(re: RegExp): RegExp {
  const flags = re.flags.includes("g") ? re.flags : `${re.flags}g`;
  return new RegExp(re.source, flags);
}

/**
 * Recursively mask object properties whose names match `keys`
 * (case-insensitively). Operates on copies so host objects are never mutated.
 */
export function createKeyRedactor(
  keys: string[],
  replacement = DEFAULT_REPLACEMENT,
): RedactHook {
  const keySet = new Set(keys.map((k) => k.toLowerCase()));
  return (obj) => {
    try {
      if (keySet.size === 0) return obj;
      return scrubObject(obj, keySet, null, replacement);
    } catch {
      return null;
    }
  };
}

/**
 * Mask common PII and secret patterns (emails, Bearer/API tokens, Luhn-valid
 * credit card numbers, and optional custom regexes) inside string values.
 * Operates on copies so host objects are never mutated.
 */
export function createPiiRedactor(options: PiiRedactorOptions = {}): RedactHook {
  const replacement = options.replacement ?? DEFAULT_REPLACEMENT;
  const maskEmails = options.emails !== false;
  const maskTokens = options.tokens !== false;
  const maskCards = options.creditCards !== false;
  const customPatterns = (options.patterns ?? []).map(cloneGlobalRegex);

  const scrubString = (input: string): string => {
    let text = input;
    if (maskTokens) {
      text = text.replace(BEARER_RE, `$1${replacement}`);
      text = text.replace(API_KEY_RE, replacement);
    }
    if (maskEmails) {
      text = text.replace(EMAIL_RE, replacement);
    }
    if (maskCards) {
      text = text.replace(CARD_CANDIDATE_RE, (match) => {
        const trimmed = match.trim();
        return passesLuhn(trimmed) ? match.replace(trimmed, replacement) : match;
      });
    }
    for (const pattern of customPatterns) {
      pattern.lastIndex = 0;
      text = text.replace(pattern, replacement);
    }
    return text;
  };

  return (obj) => {
    try {
      return scrubObject(obj, null, scrubString, replacement);
    } catch {
      return null;
    }
  };
}

/**
 * Chain multiple redaction hooks in order. Drops the object if any hook
 * returns `null`, `undefined`, `false`, or throws.
 */
export function composeRedactors(...hooks: RedactHook[]): RedactHook {
  return (obj) => {
    let current: Trace | Span = obj;
    for (const hook of hooks) {
      try {
        const next = hook(current);
        if (!next) return null;
        current = next;
      } catch {
        return null;
      }
    }
    return current;
  };
}
