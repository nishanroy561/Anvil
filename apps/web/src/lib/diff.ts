export type DiffLine = {
  kind: "context" | "removed" | "added";
  text: string;
};

const MAX_DIFF_LINES = 400;

/**
 * Line-based diff of two editor texts via LCS. Returns `null` when either
 * side exceeds MAX_DIFF_LINES, so callers can fall back to showing both
 * texts plainly instead of computing an unwieldy comparison.
 */
export function diffTextLines(before: string, after: string): DiffLine[] | null {
  const a = before.split("\n");
  const b = after.split("\n");
  if (a.length > MAX_DIFF_LINES || b.length > MAX_DIFF_LINES) return null;

  const dp: number[][] = Array.from({ length: a.length + 1 }, () =>
    new Array<number>(b.length + 1).fill(0),
  );
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }

  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ kind: "context", text: a[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      out.push({ kind: "removed", text: a[i] });
      i++;
    } else {
      out.push({ kind: "added", text: b[j] });
      j++;
    }
  }
  while (i < a.length) {
    out.push({ kind: "removed", text: a[i] });
    i++;
  }
  while (j < b.length) {
    out.push({ kind: "added", text: b[j] });
    j++;
  }
  return out;
}
