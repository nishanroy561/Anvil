import type { EvalRun } from "@/lib/types";

type Target = EvalRun["target_config"];

const FIELDS = [
  ["Mode", "mode"],
  ["Model", "model"],
  ["Temperature", "temperature"],
  ["Max tokens", "max_tokens"],
] as const;

// Keep unchanged context and highlight the differing span on each side.
// Work by line so a long template still takes linear time and space.
function promptRanges(a: string, b: string) {
  const left = a.split("\n");
  const right = b.split("\n");
  let first = 0;
  while (first < Math.min(left.length, right.length) && left[first] === right[first]) first++;
  let tail = 0;
  while (
    tail < Math.min(left.length, right.length) - first &&
    left[left.length - 1 - tail] === right[right.length - 1 - tail]
  ) {
    tail++;
  }
  return { left, right, first, tail };
}

function Prompt({
  label, lines, defined, first, tail, side,
}: {
  label: string;
  lines: string[];
  defined: boolean;
  first: number;
  tail: number;
  side: "a" | "b";
}) {
  const before = lines.slice(0, first);
  const changed = lines.slice(first, lines.length - tail);
  const after = lines.slice(lines.length - tail);
  const color = side === "a" ? "bg-red-500/15" : "bg-emerald-500/15";
  return (
    <div className="min-w-0 rounded-md border border-line p-2">
      <h3 className="break-words text-2xs font-medium text-ink-muted">{label}</h3>
      {defined && lines.join("\n") !== "" ? (
        <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap [overflow-wrap:anywhere] font-mono text-2xs text-ink">
          {before.length > 0 && before.join("\n")}
          {before.length > 0 && (changed.length > 0 || after.length > 0) && "\n"}
          {changed.length > 0 && (
            <mark className={`${color} text-inherit`}>{changed.join("\n")}</mark>
          )}
          {changed.length > 0 && after.length > 0 && "\n"}
          {after.length > 0 && after.join("\n")}
        </pre>
      ) : (
        <p className="mt-1 text-2xs text-ink-faint">{defined ? "Empty prompt" : "Prompt not recorded"}</p>
      )}
    </div>
  );
}

export function TargetConfigComparison({ a, b, nameA, nameB }: {
  a: Target;
  b: Target;
  nameA: string;
  nameB: string;
}) {
  const promptA = a?.prompt ?? null;
  const promptB = b?.prompt ?? null;
  const rows = FIELDS.map(([label, key]) => ({
    label, a: a?.[key] ?? null, b: b?.[key] ?? null,
  }));
  const promptChanged = promptA !== promptB;
  const changed = promptChanged || rows.some((row) => row.a !== row.b);

  return (
    <section aria-labelledby="target-config-title" className="min-w-0 border-b border-line px-4 py-3">
      <h2 id="target-config-title" className="font-mono text-2xs uppercase tracking-wider text-ink-faint">
        Target configuration
      </h2>
      <p className="mt-1 text-[13px] text-ink-muted">
        {!a && !b ? "Neither run has a recorded target configuration."
          : changed ? "Target settings differ between these runs."
            : "No differences in the recorded target settings."}
      </p>

      {(a || b) && (
        <div className="mt-2 grid grid-cols-[minmax(0,5rem)_minmax(0,1fr)_minmax(0,1fr)] gap-x-2 gap-y-1 text-2xs [overflow-wrap:anywhere]">
          <span />
          <p className="font-medium text-ink">{nameA}</p>
          <p className="font-medium text-ink">{nameB}</p>
          {rows.map((row) => (
            <div key={row.label} className="contents">
              <p className="text-ink-muted">
                {row.label}
                {row.a !== row.b && <span className="block text-status-warn">Changed</span>}
              </p>
              <p className="font-mono text-ink">{row.a ?? "Not recorded"}</p>
              <p className="font-mono text-ink">{row.b ?? "Not recorded"}</p>
            </div>
          ))}
        </div>
      )}

      {promptChanged ? (
        <PromptDiff a={promptA} b={promptB} nameA={nameA} nameB={nameB} />
      ) : promptA !== null ? (
        <p className="mt-2 text-2xs text-ink-muted">Prompt template unchanged.</p>
      ) : null}
    </section>
  );
}

function PromptDiff({ a, b, nameA, nameB }: {
  a: string | null;
  b: string | null;
  nameA: string;
  nameB: string;
}) {
  const { left, right, first, tail } = promptRanges(a ?? "", b ?? "");
  return (
    <details className="mt-2">
      <summary className="cursor-pointer text-[13px] text-ember">Show changed prompt templates</summary>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        <Prompt label={nameA} lines={left} defined={a !== null} first={first} tail={tail} side="a" />
        <Prompt label={nameB} lines={right} defined={b !== null} first={first} tail={tail} side="b" />
      </div>
    </details>
  );
}
