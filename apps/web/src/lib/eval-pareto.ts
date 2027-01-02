import type { ParetoRun } from "./types";

export type ParetoMetric = "mean_cost_usd" | "p95_latency_ms";
export type ParetoPoint = ParetoRun & { x: number; quality: number };

export function plotPoints(runs: ParetoRun[], metric: ParetoMetric): ParetoPoint[] {
  return runs.flatMap((run) => {
    const x = run[metric];
    return x !== null && Number.isFinite(x) &&
      run.quality !== null && Number.isFinite(run.quality)
      ? [{ ...run, x, quality: run.quality }]
      : [];
  });
}

/** The API flags the three-objective frontier. A projection has its own
 * two-objective boundary: maximize quality while minimizing the plotted x.
 * Keep all individual scatter points, but connect only the unique boundary.
 */
export function projectedFrontier(points: ParetoPoint[]): ParetoPoint[] {
  const sorted = [...points].sort((a, b) => a.x - b.x || b.quality - a.quality);
  let best = -Infinity;
  return sorted.filter((point) => {
    if (point.quality <= best) return false;
    best = point.quality;
    return true;
  });
}
