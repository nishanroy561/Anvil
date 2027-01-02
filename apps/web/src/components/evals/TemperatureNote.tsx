/** Shown wherever a temperature is, because the worker never sends one (providers.py). */
export function TemperatureNote({ value }: { value: number }) {
  return (
    <p className="text-2xs text-ink-muted">
      Temperature {value} (saved, not sent). Anvil doesn&apos;t send the saved temperature, so it has
      no effect on the output.
    </p>
  );
}
