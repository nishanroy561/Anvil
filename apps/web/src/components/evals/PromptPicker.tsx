"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { listPrompts } from "@/lib/api";
import type { Prompt, PromptVersion } from "@/lib/types";
import { usePromptVersion } from "@/lib/usePromptVersion";
import { TemperatureNote } from "@/components/evals/TemperatureNote";
import { PromptVersionView } from "@/components/prompts/PromptVersionView";
import { ErrorNote, Select, Spinner } from "@/components/ui";

function PickedVersion({
  prompt,
  number,
  onPick,
}: {
  prompt: Prompt;
  number: number;
  onPick: (version: PromptVersion | null) => void;
}) {
  const { version, failed } = usePromptVersion(prompt.id, number);

  // Null while another version loads, so a run can't start with the previous one.
  useEffect(() => onPick(version), [version]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!version) {
    return failed ? <ErrorNote message="Couldn't load this version. Try again." /> : <Spinner />;
  }
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div className="max-h-80 overflow-y-auto">
        <PromptVersionView version={version} />
      </div>
      {version.config.temperature !== null && (
        <TemperatureNote value={version.config.temperature} />
      )}
    </div>
  );
}

/** Picks a saved prompt and version. Reports the loaded version, or null while there is none. */
export function PromptPicker({
  projectId,
  onPick,
}: {
  projectId: string;
  onPick: (version: PromptVersion | null) => void;
}) {
  const [prompts, setPrompts] = useState<Prompt[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [promptId, setPromptId] = useState("");
  const [number, setNumber] = useState(1);

  function choose(prompt: Prompt) {
    setPromptId(prompt.id);
    setNumber(prompt.latest_version);
  }

  function load() {
    setFailed(false);
    listPrompts(projectId)
      .then((found) => {
        setPrompts(found);
        if (found.length > 0) choose(found[0]);
      })
      .catch(() => setFailed(true));
  }

  useEffect(load, [projectId]); // eslint-disable-line react-hooks/exhaustive-deps

  if (failed) return <ErrorNote message="Couldn't load the saved prompts." onRetry={load} />;
  if (!prompts) return <Spinner />;

  const prompt = prompts.find((p) => p.id === promptId);
  if (!prompt) {
    return (
      <p className="text-[13px] text-ink-muted">
        This project has no saved prompts.{" "}
        <Link
          href={`/p/${projectId}/prompts`}
          className="text-ink underline underline-offset-4"
        >
          Create one
        </Link>
        , or write a prompt here instead.
      </p>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-wrap gap-3">
        <label className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="text-2xs font-medium text-ink-muted">Saved prompt</span>
          <Select
            aria-label="Saved prompt"
            value={prompt.id}
            onChange={(v) => {
              const next = prompts.find((p) => p.id === v);
              if (next) choose(next);
            }}
            options={prompts.map((p) => ({ value: p.id, label: p.name }))}
            className="w-full min-w-0"
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-2xs font-medium text-ink-muted">Version</span>
          <Select
            aria-label="Version"
            value={String(number)}
            onChange={(v) => setNumber(Number(v))}
            options={Array.from(
              { length: prompt.latest_version },
              (_, i) => prompt.latest_version - i,
            ).map((n) => ({ value: String(n), label: `v${n}` }))}
            className="font-mono"
          />
        </label>
      </div>
      <PickedVersion prompt={prompt} number={number} onPick={onPick} />
    </div>
  );
}
