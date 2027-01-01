export interface Filters {
  q: string;
  status: string;
  name: string;
  model: string;
  feedback: string; // "" | "negative" | "positive" | "none"
  range: string; // "1h" | "24h" | "7d" | "30d"
  minLatencyMs: string; // "" | SLOW_MIN_LATENCY_MS
  metadataKey: string;
  metadataValue: string;
}

export const DEFAULT_FILTERS: Filters = {
  q: "",
  status: "",
  name: "",
  model: "",
  feedback: "",
  range: "24h",
  minLatencyMs: "",
  metadataKey: "",
  metadataValue: "",
};

export const RANGES = ["1h", "24h", "7d", "30d"];
export const STATUSES = ["", "ok", "error", "in_progress", "abandoned"];

// The API bound is inclusive and latency is whole milliseconds, so this is "> 2s".
const SLOW_MIN_LATENCY_MS = "2001";

export const PRESETS: { label: string; title: string; patch: Partial<Filters> }[] = [
  { label: "Errors", title: "Only traces that failed", patch: { status: "error" } },
  {
    label: "Slow (>2s)",
    title: "Only traces that took longer than 2 seconds",
    patch: { minLatencyMs: SLOW_MIN_LATENCY_MS },
  },
  {
    label: "Downvoted",
    title: "Only traces an end user marked with a thumbs-down",
    patch: { feedback: "negative" },
  },
];

const PARAMS: Record<keyof Filters, string> = {
  q: "q",
  status: "status",
  name: "name",
  model: "model",
  feedback: "feedback",
  range: "range",
  minLatencyMs: "min_latency_ms",
  metadataKey: "metadata_key",
  metadataValue: "metadata_value",
};

const FILTER_KEYS = Object.keys(PARAMS) as (keyof Filters)[];

// Filters the bar shows as fixed choices. Anything else in a hand-edited URL is
// ignored, so the list is never narrowed by a value the bar cannot display.
const ALLOWED: Partial<Record<keyof Filters, string[]>> = {
  status: STATUSES,
  feedback: ["negative", "positive", "none"],
  range: RANGES,
  minLatencyMs: [SLOW_MIN_LATENCY_MS],
};

export function filtersFromSearch(search: string): Filters {
  const params = new URLSearchParams(search);
  const filters = { ...DEFAULT_FILTERS };
  for (const key of FILTER_KEYS) {
    const value = params.get(PARAMS[key]);
    if (value === null) continue;
    const allowed = ALLOWED[key];
    if (!allowed || allowed.includes(value)) filters[key] = value;
  }
  return filters;
}

/** Writes filters into `search`, dropping defaults and keeping unrelated params. */
export function filtersToSearch(filters: Filters, search = ""): string {
  const params = new URLSearchParams(search);
  for (const key of FILTER_KEYS) {
    if (filters[key] === DEFAULT_FILTERS[key]) params.delete(PARAMS[key]);
    else params.set(PARAMS[key], filters[key]);
  }
  return params.toString();
}

export function sameFilters(a: Filters, b: Filters): boolean {
  return FILTER_KEYS.every((key) => a[key] === b[key]);
}

export function isPresetActive(filters: Filters, patch: Partial<Filters>): boolean {
  return sameFilters(filters, { ...filters, ...patch });
}

/** The change a click on a preset makes: apply it, or undo it if already active. */
export function togglePreset(filters: Filters, patch: Partial<Filters>): Partial<Filters> {
  if (!isPresetActive(filters, patch)) return patch;
  const keys = Object.keys(patch) as (keyof Filters)[];
  return Object.fromEntries(keys.map((key) => [key, DEFAULT_FILTERS[key]]));
}
