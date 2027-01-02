import type { DriftMode } from "./types";

export const DRIFT_MODE_LABELS: Record<DriftMode, string> = {
  threshold: "Threshold",
  e_process: "Anytime-Valid e-Process",
};

export function monitorDriftFields(mode: DriftMode, datasetId: string, cadence: string) {
  const minutes = cadence.trim() === "" ? null : Number(cadence);
  if (minutes !== null && (!Number.isInteger(minutes) || minutes < 1 || minutes > 10080)) {
    throw new Error("Anchor cadence must be a whole number from 1 to 10080 minutes.");
  }
  return {
    drift_mode: mode,
    anchor_dataset_id: datasetId || null,
    anchor_cadence_minutes: minutes,
  };
}
