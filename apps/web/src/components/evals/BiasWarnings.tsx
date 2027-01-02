import { biasWarnings } from "@/lib/eval-warnings";
import type { EvalRun, RunComparison } from "@/lib/types";

export function BiasWarnings({
  run,
  label,
  warnings,
}: {
  run: EvalRun;
  label?: string;
  warnings?: RunComparison["warnings"];
}) {
  const messages = biasWarnings(run, warnings);
  if (!messages.length) return null;

  return (
    <aside
      aria-label={label ? `Evaluation warnings for ${label}` : "Evaluation warnings"}
      className={`col-span-full rounded-lg border border-status-warn/30 bg-status-warn/5 px-3 py-2 text-[13px] text-status-warn [overflow-wrap:anywhere] ${label ? "mt-3" : ""}`}
    >
      {label && <p className="mb-1 font-medium">{label}</p>}
      <ul className="space-y-1">
        {messages.map((message) => <li key={message}>{message}</li>)}
      </ul>
    </aside>
  );
}
