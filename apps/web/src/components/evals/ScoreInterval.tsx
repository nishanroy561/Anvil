import type { EvalRun } from "@/lib/types";

type Grader = NonNullable<EvalRun["summary"]>["graders"][string];

export function ScoreInterval({ ci, mean }: Pick<Grader, "ci" | "mean">) {
  if (!ci) {
    return <p className="mt-2 font-mono text-2xs text-ink-muted">95% CI unavailable</p>;
  }
  const [lo, hi] = ci;
  return (
    <div className="mt-2">
      <p className="flex flex-wrap gap-x-1 font-mono text-2xs tabular-nums text-ink-muted">
        <span><span aria-hidden="true">95% CI</span><span className="sr-only">95% confidence interval</span></span>
        <span>[{lo.toFixed(2)}, {hi.toFixed(2)}]</span>
      </p>
      {/* A shared 0–1 scale keeps intervals comparable across graders. */}
      <div aria-hidden="true" className="relative mx-1 mt-1 h-2">
        <div className="absolute inset-x-0 top-1/2 h-px bg-line-strong" />
        <div
          className="absolute inset-y-0 flex items-center border-x border-ember-bright"
          style={{ left: `${lo * 100}%`, right: `${(1 - hi) * 100}%` }}
        >
          <div className="h-0.5 w-full bg-ember-bright" />
        </div>
        {mean !== null && (
          <div
            className="absolute size-2 -translate-x-1/2 rounded-full bg-ink"
            style={{ left: `${mean * 100}%` }}
          />
        )}
      </div>
    </div>
  );
}
