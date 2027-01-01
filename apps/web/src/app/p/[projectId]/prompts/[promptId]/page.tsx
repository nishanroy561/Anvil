"use client";

import clsx from "clsx";
import Link from "next/link";
import { useEffect, useState } from "react";
import {
  ApiError,
  archivePrompt,
  createPromptVersion,
  getPrompt,
  getPromptVersion,
  listPromptVersions,
} from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { draftContent, draftFrom, isUnchanged, type PromptDraft } from "@/lib/prompts";
import type { Prompt, PromptVersion, PromptVersionSummary } from "@/lib/types";
import { PromptFields } from "@/components/prompts/PromptFields";
import { PromptVersionDiff, PromptVersionView } from "@/components/prompts/PromptVersionView";
import { ErrorNote, Spinner } from "@/components/ui";

/** Loads one version's text. Saved versions never change, so only the number matters. */
function useVersion(promptId: string, number: number) {
  const [version, setVersion] = useState<PromptVersion | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let stale = false;
    setFailed(false);
    getPromptVersion(promptId, number)
      .then((v) => {
        if (!stale) setVersion(v);
      })
      .catch(() => {
        if (!stale) setFailed(true);
      });
    return () => {
      stale = true;
    };
  }, [promptId, number]);
  return { version: version?.version === number ? version : null, failed };
}

function Loading({ failed }: { failed: boolean }) {
  return failed ? <ErrorNote message="Couldn't load this version. Try again." /> : <Spinner />;
}

function SelectedVersion({ promptId, number }: { promptId: string; number: number }) {
  const { version, failed } = useVersion(promptId, number);
  return version ? <PromptVersionView version={version} /> : <Loading failed={failed} />;
}

function VersionSelect({
  label,
  value,
  latest,
  onChange,
}: {
  label: string;
  value: number;
  latest: number;
  onChange: (next: number) => void;
}) {
  return (
    <label className="flex items-center gap-2 text-[13px] text-ink-muted">
      {label}
      <select
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="field cursor-pointer font-mono"
      >
        {Array.from({ length: latest }, (_, i) => latest - i).map((n) => (
          <option key={n} value={n}>
            v{n}
          </option>
        ))}
      </select>
    </label>
  );
}

function Compare({ promptId, latest }: { promptId: string; latest: number }) {
  const [from, setFrom] = useState(latest - 1);
  const [to, setTo] = useState(latest);
  const a = useVersion(promptId, from);
  const b = useVersion(promptId, to);
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <VersionSelect label="From" value={from} latest={latest} onChange={setFrom} />
        <VersionSelect label="To" value={to} latest={latest} onChange={setTo} />
      </div>
      {a.version && b.version ? (
        <PromptVersionDiff a={a.version} b={b.version} />
      ) : (
        <Loading failed={a.failed || b.failed} />
      )}
    </div>
  );
}

function NewVersionForm({
  promptId,
  base,
  onSaved,
}: {
  promptId: string;
  base: PromptVersion;
  onSaved: () => void;
}) {
  const [draft, setDraft] = useState<PromptDraft>(() => draftFrom(base));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const unchanged = isUnchanged(draft, base);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await createPromptVersion(promptId, draftContent(draft));
      onSaved();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? (err.fieldMessage ?? err.message)
          : "Couldn't save the version. Try again.",
      );
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="flex min-w-0 flex-col gap-3">
      <PromptFields draft={draft} onChange={setDraft} />
      {error && <ErrorNote message={error} />}
      <div className="flex items-center gap-3">
        <button type="submit" disabled={busy || unchanged || !draft.user} className="btn-ember">
          {busy ? <Spinner className="text-iron-950" /> : "Save version"}
        </button>
        <span className="text-2xs text-ink-muted">
          {unchanged
            ? `Nothing has changed since v${base.version}.`
            : "Saved as a new version. Earlier ones stay as they are."}
        </span>
      </div>
    </form>
  );
}

function NewVersion({
  promptId,
  latest,
  onSaved,
}: {
  promptId: string;
  latest: number;
  onSaved: () => void;
}) {
  const { version, failed } = useVersion(promptId, latest);
  return version ? (
    <NewVersionForm promptId={promptId} base={version} onSaved={onSaved} />
  ) : (
    <Loading failed={failed} />
  );
}

export default function PromptDetailPage({
  params,
}: {
  params: { projectId: string; promptId: string };
}) {
  const { projectId, promptId } = params;
  const [prompt, setPrompt] = useState<Prompt | null>(null);
  const [versions, setVersions] = useState<PromptVersionSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState(1);
  const [mode, setMode] = useState<"view" | "compare" | "new">("view");
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    setError(null);
    try {
      const [p, page] = await Promise.all([getPrompt(promptId), listPromptVersions(promptId)]);
      setPrompt(p);
      setVersions(page.items);
      setTotal(page.total);
      setSelected(p.latest_version);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 404
          ? "This prompt doesn't exist."
          : "Couldn't load the prompt. Check that the API is running.",
      );
    }
  }

  useEffect(() => {
    void load();
  }, [promptId]); // eslint-disable-line react-hooks/exhaustive-deps

  async function loadOlder() {
    try {
      const page = await listPromptVersions(promptId, versions.length);
      // A version saved meanwhile shifts the offset, so drop any row already listed.
      const oldest = versions[versions.length - 1].version;
      setVersions([...versions, ...page.items.filter((v) => v.version < oldest)]);
      setTotal(page.total);
    } catch {
      setError("Couldn't load older versions. Try again.");
    }
  }

  async function onArchive() {
    setConfirming(false);
    try {
      await archivePrompt(promptId);
      setMode("view");
      await load();
    } catch {
      setError("Couldn't archive the prompt. Try again.");
    }
  }

  const toggle = (next: "compare" | "new") => setMode((m) => (m === next ? "view" : next));

  return (
    <div className="flex h-screen flex-col">
      <header className="border-b border-line px-4 py-3">
        <nav aria-label="Breadcrumb" className="mb-1 font-mono text-2xs text-ink-faint">
          <Link href={`/p/${projectId}/prompts`} className="hover:text-ink">
            Prompts
          </Link>
          <span className="mx-1">/</span>
        </nav>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="min-w-0 font-display text-base font-semibold tracking-tight [overflow-wrap:anywhere]">
            {prompt?.name ?? "…"}
          </h1>
          {prompt?.archived_at && (
            <span className="font-mono text-2xs text-ink-faint">archived</span>
          )}
          {prompt && (
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {prompt.latest_version > 1 && (
                <button
                  type="button"
                  onClick={() => toggle("compare")}
                  aria-pressed={mode === "compare"}
                  className="btn-ghost"
                >
                  {mode === "compare" ? "Close comparison" : "Compare"}
                </button>
              )}
              {!prompt.archived_at &&
                (confirming ? (
                  <>
                    <span className="text-[13px] text-ink-muted">Archive for good?</span>
                    <button type="button" onClick={onArchive} className="btn-ghost">
                      Yes, archive
                    </button>
                    <button type="button" onClick={() => setConfirming(false)} className="btn-ghost">
                      Cancel
                    </button>
                  </>
                ) : (
                  <button type="button" onClick={() => setConfirming(true)} className="btn-ghost">
                    Archive
                  </button>
                ))}
              {!prompt.archived_at && (
                <button type="button" onClick={() => toggle("new")} className="btn-ember">
                  {mode === "new" ? "Close" : "New version"}
                </button>
              )}
            </div>
          )}
        </div>
        {prompt?.description && (
          <p className="mt-1 text-[13px] text-ink-muted [overflow-wrap:anywhere]">
            {prompt.description}
          </p>
        )}
      </header>

      {error && (
        <div className="px-4 pt-3">
          <ErrorNote message={error} onRetry={load} />
        </div>
      )}

      {prompt ? (
        <div className="flex min-h-0 flex-1 flex-col md:flex-row">
          <nav
            aria-label="Versions"
            className="max-h-40 shrink-0 overflow-y-auto border-b border-line md:max-h-none md:w-56 md:border-b-0 md:border-r"
          >
            {versions.map((v) => (
              <button
                key={v.id}
                type="button"
                onClick={() => {
                  setSelected(v.version);
                  setMode("view");
                }}
                aria-current={mode === "view" && v.version === selected ? "true" : undefined}
                className={clsx(
                  "flex w-full cursor-pointer items-baseline justify-between gap-2 px-4 py-2 text-left font-mono text-2xs transition-colors duration-150 hover:bg-iron-850",
                  mode === "view" && v.version === selected
                    ? "bg-iron-800 text-ink"
                    : "text-ink-muted",
                )}
              >
                <span>v{v.version}</span>
                <span className="text-ink-faint">{formatDateTime(v.created_at)}</span>
              </button>
            ))}
            {versions.length < total && (
              <button type="button" onClick={loadOlder} className="btn-ghost m-2">
                Load older
              </button>
            )}
          </nav>
          <div className="min-h-0 min-w-0 flex-1 overflow-y-auto p-4">
            {mode === "compare" ? (
              <Compare promptId={promptId} latest={prompt.latest_version} />
            ) : mode === "new" ? (
              <NewVersion
                promptId={promptId}
                latest={prompt.latest_version}
                onSaved={() => {
                  setMode("view");
                  void load();
                }}
              />
            ) : (
              <SelectedVersion promptId={promptId} number={selected} />
            )}
          </div>
        </div>
      ) : (
        !error && (
          <div className="flex flex-1 items-center justify-center">
            <Spinner />
          </div>
        )
      )}
    </div>
  );
}
