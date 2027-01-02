import type { GraderComparison, RunComparison } from "./types";

function pct(value: number | null): string {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

export function signed(value: number | null, digits = 2): string {
  if (value === null) return "—";
  const s = value.toFixed(digits);
  return value > 0 ? `+${s}` : s;
}

function escapeInline(value: string): string {
  return value.replace(/\r?\n/g, " ").trim();
}

function escapeCell(value: string): string {
  return escapeInline(value).replace(/\|/g, "\\|");
}

function formatScore(value: number | null): string {
  return value === null ? "—" : value.toFixed(2);
}

function formatPValue(value: number | null): string {
  if (value === null) return "—";
  return value < 0.001 ? value.toExponential(1) : value.toFixed(3);
}

export function verdictSentence(g: GraderComparison, nameA: string, nameB: string): string {
  if (g.verdict === "inconclusive") {
    switch (g.reason) {
      case "no_paired_scores":
        return `${g.grader}: no items were scored by both runs, so there is nothing to compare.`;
      case "tautological":
        return `${g.grader}: both runs graded each output against itself, so neither number measured anything. Edit the dataset's expected outputs, or run against a target model.`;
      case "insufficient_data":
        return `${g.grader}: not enough data to call it — ${g.n} item${g.n === 1 ? "" : "s"} compared, and it takes at least 30 before a difference this size can be told apart from chance.`;
      default:
        return `${g.grader}: not enough data to call it — the range of plausible values (${signed(g.ci?.[0] ?? null)} to ${signed(g.ci?.[1] ?? null)}) still includes "no change".`;
    }
  }
  const direction = g.verdict === "improved" ? "raised" : "lowered";
  return `${nameB} ${direction} ${g.grader} ${pct(g.mean_a)} → ${pct(g.mean_b)} vs ${nameA} — significant, CI ${signed(g.ci?.[0] ?? null)} to ${signed(g.ci?.[1] ?? null)}.`;
}

export function formatComparisonMarkdown(
  comparison: RunComparison,
  rawNameA: string,
  rawNameB: string,
): string {
  const nameA = escapeInline(rawNameA || "Run A");
  const nameB = escapeInline(rawNameB || "Run B");
  const totalItems = Math.max(comparison.run_a.total_items, comparison.run_b.total_items);
  const partialNote = comparison.partial
    ? " (the dataset changed between these runs — only shared items are comparable)"
    : "";

  const lines: string[] = [
    `### Eval Run Comparison: ${nameA} → ${nameB}`,
    "",
    `Compared on ${comparison.compared_items} of ${totalItems} items${partialNote}.`,
    "",
  ];

  if (comparison.graders.length === 0) {
    lines.push("These runs share no graders to compare.");
    return lines.join("\n");
  }

  for (const g of comparison.graders) {
    lines.push(`- ${escapeInline(verdictSentence(g, nameA, nameB))}`);
  }

  const called = comparison.graders.filter((g) => g.verdict !== "inconclusive");
  if (called.length === 0) {
    lines.push("", "_Nothing here reaches significance._");
  }

  lines.push(
    "",
    `| Grader | ${escapeCell(nameA)} | ${escapeCell(nameB)} | Delta | 95% CI | p | n | Verdict |`,
    "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- |",
  );

  for (const g of comparison.graders) {
    const ci = g.ci ? `${signed(g.ci[0])} … ${signed(g.ci[1])}` : "—";
    lines.push(
      `| ${escapeCell(g.grader)} | ${formatScore(g.mean_a)} | ${formatScore(g.mean_b)} | ${signed(g.delta)} | ${ci} | ${formatPValue(g.p_value)} | ${g.n} | ${g.verdict} |`,
    );
  }

  return lines.join("\n");
}
