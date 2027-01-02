import type { EvalRun } from "@/lib/types";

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
  label, lines, defined, missing, first, tail, side,
}: {
  label: string;
  missing: string;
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
        <p className="mt-1 text-2xs text-ink-faint">{defined ? "Empty prompt" : missing}</p>
      )}
    </div>
  );
}

const versionLabel = ({ prompt_version: v }: EvalRun) => (v ? `${v.name} v${v.version}` : null);

export function TargetConfigComparison({ a: runA, b: runB, nameA, nameB }: {
  a: EvalRun;
  b: EvalRun;
  nameA: string;
  nameB: string;
}) {
  const a = runA.target_config;
  const b = runB.target_config;
  const promptA = a?.prompt ?? null;
  const promptB = b?.prompt ?? null;
  // An empty system text is never sent, so it counts as none.
  const systemA = a?.system || null;
  const systemB = b?.system || null;
  const rows = FIELDS.map(([label, key]) => {
    const values = { a: a?.[key] ?? null, b: b?.[key] ?? null };
    return { label, ...values, changed: values.a !== values.b };
  });
  const promptChanged = promptA !== promptB;
  const systemChanged = systemA !== systemB;
  const linked = Boolean(runA.prompt_version_id || runB.prompt_version_id);
  // By id: an archived prompt's name can be reused, so two labels can match.
  const versionChanged = runA.prompt_version_id !== runB.prompt_version_id;
  const changed =
    promptChanged || systemChanged || versionChanged || rows.some((row) => row.changed);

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
          {linked && (
            <div className="contents">
              <p className="text-ink-muted">
                Prompt version
                {versionChanged && <span className="block text-status-warn">Changed</span>}
              </p>
              <p className="font-mono text-ink">{versionLabel(runA) ?? "None"}</p>
              <p className="font-mono text-ink">{versionLabel(runB) ?? "None"}</p>
            </div>
          )}
          {rows.map((row) => (
            <div key={row.label} className="contents">
              <p className="text-ink-muted">
                {row.label}
                {row.changed && <span className="block text-status-warn">Changed</span>}
                {row.label === "Temperature" && (row.a !== null || row.b !== null) && (
                  <span className="block">Saved, not sent</span>
                )}
              </p>
              <p className="font-mono text-ink">{row.a ?? "Not recorded"}</p>
              <p className="font-mono text-ink">{row.b ?? "Not recorded"}</p>
            </div>
          ))}
        </div>
      )}

      {systemChanged ? (
        <PromptDiff
          title="Show changed system text"
          missing="No system text"
          a={systemA}
          b={systemB}
          nameA={nameA}
          nameB={nameB}
        />
      ) : systemA !== null ? (
        <p className="mt-2 text-2xs text-ink-muted">System text unchanged.</p>
      ) : null}
      {promptChanged ? (
        <PromptDiff
          title="Show changed prompt templates"
          missing="Prompt not recorded"
          a={promptA}
          b={promptB}
          nameA={nameA}
          nameB={nameB}
        />
      ) : promptA !== null ? (
        <p className="mt-2 text-2xs text-ink-muted">Prompt template unchanged.</p>
      ) : null}
    </section>
  );
}

function PromptDiff({ title, missing, a, b, nameA, nameB }: {
  title: string;
  missing: string;
  a: string | null;
  b: string | null;
  nameA: string;
  nameB: string;
}) {
  const { left, right, first, tail } = promptRanges(a ?? "", b ?? "");
  return (
    <details className="mt-2">
      <summary className="cursor-pointer text-[13px] text-ember">{title}</summary>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        <Prompt label={nameA} lines={left} defined={a !== null} missing={missing} first={first} tail={tail} side="a" />
        <Prompt label={nameB} lines={right} defined={b !== null} missing={missing} first={first} tail={tail} side="b" />
      </div>
    </details>
  );
}
