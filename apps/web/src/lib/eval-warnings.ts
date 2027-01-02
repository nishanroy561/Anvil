import type { EvalRun, RunComparison } from "./types";

export function biasWarnings(run: EvalRun, warnings: RunComparison["warnings"] = []) {
  // Compare can repeat the same warning already attached to a run summary.
  const matching = warnings.filter((w) => w.run_id === run.id);
  const messages = new Set<string>();
  for (const warning of [...(run.summary?.warnings ?? []), ...matching]) {
    if (warning.code === "self_enhancement_bias") {
      messages.add(`${warning.grader} · Possible self-enhancement bias. ${warning.message}`);
    }
  }

  for (const [name, grader] of Object.entries(run.summary?.graders ?? {})) {
    if (!grader.verbosity_bias) continue;
    const rho = grader.length_score_correlation;
    const detail = rho != null && Number.isFinite(rho) ? ` (Spearman ρ = ${rho.toFixed(2)})` : "";
    messages.add(`${name} · Possible verbosity bias. Longer outputs tended to score higher${detail}.`);
  }
  return Array.from(messages);
}
