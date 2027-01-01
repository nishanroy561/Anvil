import type { PromptDraft } from "@/lib/prompts";

// The API enforces these too (schemas/prompts.py).
const MAX_TEMPLATE = 50_000;

const LABEL = "text-2xs font-medium uppercase tracking-wider text-ink-muted";
const TEXTAREA =
  "w-full rounded-md border border-line bg-iron-950 p-2 font-mono text-2xs leading-relaxed text-ink placeholder:text-ink-faint focus:border-ember focus:outline-none";

export function PromptFields({
  draft,
  onChange,
}: {
  draft: PromptDraft;
  onChange: (next: PromptDraft) => void;
}) {
  const set =
    (field: keyof PromptDraft) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
      onChange({ ...draft, [field]: e.target.value });

  return (
    <div className="flex min-w-0 flex-col gap-3">
      <label className="flex flex-col gap-1">
        <span className={LABEL}>System template (optional)</span>
        <textarea
          value={draft.system}
          onChange={set("system")}
          maxLength={MAX_TEMPLATE}
          rows={4}
          placeholder="You are a support agent."
          className={TEXTAREA}
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>User template</span>
        <textarea
          value={draft.user}
          onChange={set("user")}
          maxLength={MAX_TEMPLATE}
          required
          rows={6}
          placeholder="Answer this question: {{question}}"
          className={TEXTAREA}
        />
      </label>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="flex min-w-0 flex-col gap-1">
          <span className={LABEL}>Model</span>
          <input
            value={draft.model}
            onChange={set("model")}
            maxLength={200}
            placeholder="Not set"
            className="field min-w-0 font-mono"
          />
        </label>
        <label className="flex min-w-0 flex-col gap-1">
          <span className={LABEL}>Temperature</span>
          <input
            type="number"
            min={0}
            max={2}
            step="any"
            value={draft.temperature}
            onChange={set("temperature")}
            placeholder="Not set"
            className="field min-w-0 font-mono"
          />
        </label>
        <label className="flex min-w-0 flex-col gap-1">
          <span className={LABEL}>Max tokens</span>
          <input
            type="number"
            min={1}
            max={32000}
            value={draft.maxTokens}
            onChange={set("maxTokens")}
            placeholder="Not set"
            className="field min-w-0 font-mono"
          />
        </label>
      </div>
    </div>
  );
}
