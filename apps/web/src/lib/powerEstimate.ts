import type { PowerEstimateParams } from "./types";

export interface PowerFormInput {
  /** Target shift in percent, as typed. */
  mdePercent: number;
  baselineMode: "std" | "rate";
  baselineValue: number;
  alpha: number;
  power: number;
  paired: boolean;
  correlation?: number;
}

export type PowerFormResult =
  | { ok: true; params: PowerEstimateParams }
  | { ok: false; error: string };

const isFraction = (value: number) => Number.isFinite(value) && value > 0 && value < 1;

/**
 * Turns the drawer's raw fields into API parameters, refusing anything the
 * endpoint would reject instead of sending it and showing a 422.
 */
export function toPowerParams(input: PowerFormInput): PowerFormResult {
  const mde = input.mdePercent / 100;
  if (!Number.isFinite(mde) || mde <= 0 || mde > 1) {
    return { ok: false, error: "Target shift must be between 0 and 100 percent." };
  }
  if (!isFraction(input.alpha)) {
    return { ok: false, error: "Alpha must be between 0 and 1." };
  }
  if (!isFraction(input.power)) {
    return { ok: false, error: "Power must be between 0 and 1." };
  }
  if (input.baselineMode === "std") {
    if (!Number.isFinite(input.baselineValue) || input.baselineValue <= 0) {
      return { ok: false, error: "Baseline score spread must be greater than 0." };
    }
    return {
      ok: true,
      params: { mde, baselineStd: input.baselineValue, alpha: input.alpha, power: input.power },
    };
  }
  if (!isFraction(input.baselineValue)) {
    return { ok: false, error: "Baseline pass rate must be between 0 and 1." };
  }
  if (input.paired) {
    const correlation = input.correlation ?? 0;
    if (!Number.isFinite(correlation) || correlation <= -1 || correlation >= 1) {
      return { ok: false, error: "Correlation must be between -1 and 1, and less than 1." };
    }
    return {
      ok: true,
      params: { mde, baselineRate: input.baselineValue, alpha: input.alpha, power: input.power, correlation },
    };
  }
  return {
    ok: true,
    params: { mde, baselineRate: input.baselineValue, alpha: input.alpha, power: input.power },
  };
}

/** How the dataset's own size compares with what the estimate asks for. */
export function describeShortfall(
  requiredN: number,
  itemCount: number | null | undefined,
): string | null {
  if (typeof itemCount !== "number" || !Number.isFinite(itemCount)) return null;
  const gap = requiredN - itemCount;
  if (gap <= 0) return `This dataset has ${itemCount.toLocaleString()} items — enough for this shift.`;
  return `This dataset has ${itemCount.toLocaleString()} items — about ${gap.toLocaleString()} more needed.`;
}
