"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ApiError, createPrompt, listPrompts } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { EMPTY_DRAFT, draftContent, type PromptDraft } from "@/lib/prompts";
import type { Prompt } from "@/lib/types";
import { PromptFields } from "@/components/prompts/PromptFields";
import { ErrorNote, Spinner } from "@/components/ui";

const COLUMNS = "grid grid-cols-[minmax(0,1fr)_60px_140px] items-center gap-x-3";

function CreateForm({ projectId }: { projectId: string }) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [draft, setDraft] = useState<PromptDraft>(EMPTY_DRAFT);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const prompt = await createPrompt(projectId, {
        name: name.trim(),
        description: description.trim() || null,
        ...draftContent(draft),
      });
      router.push(`/p/${projectId}/prompts/${prompt.id}`);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? (err.fieldMessage ?? err.message)
          : "Couldn't create the prompt. Try again.",
      );
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={onSubmit}
      className="flex flex-col gap-3 border-b border-line bg-iron-900 px-4 py-3"
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex min-w-0 flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">Name</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={256}
            required
            className="field min-w-0"
          />
        </label>
        <label className="flex min-w-0 flex-col gap-1">
          <span className="text-2xs font-medium uppercase tracking-wider text-ink-muted">
            Description (optional)
          </span>
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            maxLength={2000}
            className="field min-w-0"
          />
        </label>
      </div>
      <PromptFields draft={draft} onChange={setDraft} />
      {error && <ErrorNote message={error} />}
      <button
        type="submit"
        disabled={busy || !name.trim() || !draft.user}
        className="btn-ember self-start"
      >
        {busy ? <Spinner className="text-iron-950" /> : "Create prompt"}
      </button>
    </form>
  );
}

export default function PromptsPage({ params }: { params: { projectId: string } }) {
  const { projectId } = params;
  const [prompts, setPrompts] = useState<Prompt[] | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    let stale = false;
    setError(null);
    listPrompts(projectId, showArchived)
      .then((rows) => {
        if (!stale) setPrompts(rows);
      })
      .catch(() => {
        if (!stale) setError("Couldn't load prompts. Check that the API is running.");
      });
    return () => {
      stale = true;
    };
  };

  useEffect(load, [projectId, showArchived]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="flex h-screen flex-col">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
        <div className="flex items-baseline gap-3">
          <h1 className="font-display text-base font-semibold tracking-tight">Prompts</h1>
          {prompts && <span className="font-mono text-2xs text-ink-faint">{prompts.length}</span>}
        </div>
        <div className="flex items-center gap-3">
          <label className="flex cursor-pointer items-center gap-1.5 text-[13px] text-ink-muted">
            <input
              type="checkbox"
              checked={showArchived}
              onChange={(e) => setShowArchived(e.target.checked)}
            />
            Show archived
          </label>
          <button type="button" onClick={() => setCreating((v) => !v)} className="btn-ember">
            {creating ? "Close" : "New prompt"}
          </button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        {error && (
          <div className="px-4 pt-3">
            <ErrorNote message={error} onRetry={load} />
          </div>
        )}
        {creating && <CreateForm projectId={projectId} />}

        {prompts === null ? (
          !error && (
            <div className="flex flex-1 items-center justify-center">
              <Spinner />
            </div>
          )
        ) : prompts.length === 0 ? (
          <div className="flex flex-1 items-center justify-center p-8">
            <div className="max-w-md text-center">
              <h2 className="font-display text-base font-semibold">No prompts yet</h2>
              <p className="mt-2 text-[13px] leading-relaxed text-ink-muted">
                Save a prompt here to keep every version of it. A saved version never changes, and
                you can compare any two.
              </p>
            </div>
          </div>
        ) : (
          <div>
            <div
              className={`${COLUMNS} border-b border-line px-4 py-2 font-mono text-2xs uppercase tracking-wider text-ink-faint`}
            >
              <span>Name</span>
              <span className="text-right">Latest</span>
              <span className="text-right">Created</span>
            </div>
            {prompts.map((p) => (
              <div
                key={p.id}
                className={`${COLUMNS} border-b border-line/50 px-4 py-2.5 transition-colors duration-150 hover:bg-iron-850`}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <Link
                      href={`/p/${projectId}/prompts/${p.id}`}
                      className="min-w-0 truncate text-[13px] text-ink hover:underline"
                    >
                      {p.name}
                    </Link>
                    {p.archived_at && (
                      <span className="shrink-0 font-mono text-2xs text-ink-faint">archived</span>
                    )}
                  </div>
                  {p.description && (
                    <p className="truncate text-2xs text-ink-muted">{p.description}</p>
                  )}
                </div>
                <span className="text-right font-mono text-2xs text-ink">v{p.latest_version}</span>
                <span className="text-right font-mono text-2xs text-ink-muted">
                  {formatDateTime(p.created_at)}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
