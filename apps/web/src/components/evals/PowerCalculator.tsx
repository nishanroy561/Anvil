"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { getPowerEstimate } from "@/lib/api";
import type { PowerEstimate } from "@/lib/types";
import { Spinner } from "@/components/ui";

const inputClass =
  "w-24 rounded-md border border-line bg-iron-950 px-2 py-1 font-mono text-2xs text-ink focus:border-ember focus:outline-none";

function asNumber(value: string, fallback: number): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

/**
 * Drawer that sizes an evaluation before it is launched: how many items a
 * comparison needs to detect a given shift, and whether this dataset has them.
 */
export function PowerCalculator({
  projectId,
  itemCount,
}: {
  projectId: string;
  itemCount?: number | null;
}) {
  const [open, setOpen] = useState(false);
  const [mdePercent, setMdePercent] = useState("5");
  const [baselineMode, setBaselineMode] = useState<"std" | "rate">("std");
  const [baselineStd, setBaselineStd] = useState("20");
  const [baselineRate, setBaselineRate] = useState("0.5");
  const [alpha, setAlpha] = useState("0.05");
  const [power, setPower] = useState("0.8");
  const [paired, setPaired] = useState(false);
  const [correlation, setCorrelation] = useState("0.5");
  const [estimate, setEstimate] = useState<PowerEstimate | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    closeRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const mde = asNumber(mdePercent, 0) / 100;
    if (!(mde > 0 && mde <= 1)) {
      setError("Target shift must be between 0 and 100 percent.");
      setEstimate(null);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const next = await getPowerEstimate(projectId, {
        mde,
        baselineStd: baselineMode === "std" ? asNumber(baselineStd, 0) : undefined,
        baselineRate: baselineMode === "rate" ? asNumber(baselineRate, 0) : undefined,
        alpha: asNumber(alpha, 0.05),
        power: asNumber(power, 0.8),
        correlation: paired ? asNumber(correlation, 0.5) : undefined,
      });
      setEstimate(next);
    } catch (err) {
      setEstimate(null);
      setError(err instanceof Error ? err.message : "Could not estimate the sample size.");
    } finally {
      setBusy(false);
    }
  }

  const shortfall =
    estimate && typeof itemCount === "number" ? estimate.required_n - itemCount : null;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="rounded-md border border-line px-2.5 py-1.5 text-2xs font-medium text-ink-muted transition-colors hover:border-ember hover:text-ink"
      >
        Power calculator
      </button>

      {open && (
        <div className="fixed inset-0 z-50 flex justify-end bg-iron-950/70" onClick={() => setOpen(false)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="power-calculator-title"
            className="h-full w-full max-w-md overflow-y-auto border-l border-line bg-iron-900 p-4"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="mb-3 flex items-start justify-between gap-3">
              <div>
                <h2 id="power-calculator-title" className="text-sm font-semibold text-ink">
                  Sample size &amp; power
                </h2>
                <p className="mt-0.5 text-2xs text-ink-muted">
                  How many items a comparison needs before the shift you care about is detectable.
                </p>
              </div>
              <button
                ref={closeRef}
                type="button"
                onClick={() => setOpen(false)}
                aria-label="Close power calculator"
                className="rounded-md border border-line px-2 py-1 text-2xs text-ink-muted hover:text-ink"
              >
                Close
              </button>
            </div>

            <form onSubmit={submit} className="space-y-3">
              <label className="flex items-center justify-between gap-2 text-2xs text-ink-muted">
                <span>Target shift to detect (%)</span>
                <input
                  type="number"
                  step="0.1"
                  min="0.1"
                  max="100"
                  value={mdePercent}
                  onChange={(event) => setMdePercent(event.target.value)}
                  className={inputClass}
                />
              </label>

              <div className="space-y-2">
                <div role="group" aria-label="Baseline shape" className="flex items-center gap-1.5 text-2xs">
                  <span className="text-ink-muted">Baseline</span>
                  {(["std", "rate"] as const).map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      aria-pressed={baselineMode === mode}
                      onClick={() => setBaselineMode(mode)}
                      className={
                        baselineMode === mode
                          ? "rounded-md border border-ember px-2 py-1 text-ink"
                          : "rounded-md border border-line px-2 py-1 text-ink-muted hover:text-ink"
                      }
                    >
                      {mode === "std" ? "score spread" : "pass rate"}
                    </button>
                  ))}
                </div>
                {baselineMode === "std" ? (
                  <label className="flex items-center justify-between gap-2 text-2xs text-ink-muted">
                    <span>Baseline score std</span>
                    <input
                      type="number"
                      step="0.1"
                      min="0.1"
                      value={baselineStd}
                      onChange={(event) => setBaselineStd(event.target.value)}
                      className={inputClass}
                    />
                  </label>
                ) : (
                  <label className="flex items-center justify-between gap-2 text-2xs text-ink-muted">
                    <span>Baseline pass rate (0–1)</span>
                    <input
                      type="number"
                      step="0.01"
                      min="0.01"
                      max="0.99"
                      value={baselineRate}
                      onChange={(event) => setBaselineRate(event.target.value)}
                      className={inputClass}
                    />
                  </label>
                )}
              </div>

              <label className="flex items-center justify-between gap-2 text-2xs text-ink-muted">
                <span>Alpha</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  max="0.99"
                  value={alpha}
                  onChange={(event) => setAlpha(event.target.value)}
                  className={inputClass}
                />
              </label>

              <label className="flex items-center justify-between gap-2 text-2xs text-ink-muted">
                <span>Power</span>
                <input
                  type="number"
                  step="0.05"
                  min="0.05"
                  max="0.99"
                  value={power}
                  onChange={(event) => setPower(event.target.value)}
                  className={inputClass}
                />
              </label>

              <label className="flex items-center gap-2 text-2xs text-ink-muted">
                <input
                  type="checkbox"
                  checked={paired}
                  onChange={(event) => setPaired(event.target.checked)}
                />
                <span>Paired comparison</span>
              </label>

              {paired && (
                <label className="flex items-center justify-between gap-2 text-2xs text-ink-muted">
                  <span>Assumed correlation</span>
                  <input
                    type="number"
                    step="0.05"
                    min="-0.99"
                    max="0.99"
                    value={correlation}
                    onChange={(event) => setCorrelation(event.target.value)}
                    className={inputClass}
                  />
                </label>
              )}

              <button
                type="submit"
                disabled={busy}
                className="flex items-center gap-2 rounded-md border border-ember px-3 py-1.5 text-2xs font-medium text-ink disabled:opacity-60"
              >
                {busy && <Spinner />}
                Estimate
              </button>
            </form>

            {error && (
              <p role="alert" className="mt-3 rounded-md border border-line px-2.5 py-2 text-2xs text-ink">
                {error}
              </p>
            )}

            {estimate && (
              <div className="mt-4 space-y-2 rounded-md border border-line p-3" aria-live="polite">
                <p className="text-2xs text-ink-muted">
                  {estimate.mode === "paired" ? "Paired items needed" : "Items per group needed"}
                </p>
                <p className="font-mono text-lg text-ink">{estimate.required_n.toLocaleString()}</p>
                {shortfall !== null && (
                  <p className="text-2xs text-ink-muted">
                    {shortfall <= 0
                      ? `This dataset has ${itemCount?.toLocaleString()} items — enough for this shift.`
                      : `This dataset has ${itemCount?.toLocaleString()} items — about ${shortfall.toLocaleString()} more needed.`}
                  </p>
                )}
                <p className="text-2xs text-ink-muted">{estimate.note}</p>
              </div>
            )}
          </div>
        </div>
      )}
    </>
  );
}
