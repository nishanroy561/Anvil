"use client";

import { useEffect, useState } from "react";
import { getAlertWebhook, setAlertWebhook } from "@/lib/api";
import { Spinner } from "@/components/ui";

export function WebhookPanel({ projectId }: { projectId: string }) {
  const [url, setUrl] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getAlertWebhook(projectId)
      .then((r) => {
        setUrl(r.alert_webhook_url ?? "");
        setSaved(r.alert_webhook_url);
      })
      .catch(() => setSaved(null));
  }, [projectId]);

  return (
    <section className="rounded-lg border border-line bg-iron-900 p-4">
      <h2 className="font-display text-sm font-semibold tracking-tight">Webhook</h2>
      <p className="mt-1 text-2xs leading-relaxed text-ink-muted">
        Fired and resolved events are POSTed here as JSON. Leave it empty and alerts still
        appear below — the dashboard is the always-on channel.
      </p>
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(null);
          try {
            const next = await setAlertWebhook(projectId, url.trim() || null);
            setSaved(next.alert_webhook_url);
          } catch (err) {
            setError(err instanceof Error ? err.message : "Couldn't save the webhook.");
          } finally {
            setBusy(false);
          }
        }}
        className="mt-2 flex flex-wrap items-center gap-2"
      >
        <input
          type="url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://hooks.example.com/anvil"
          aria-label="Alert webhook URL"
          className="min-w-[280px] flex-1 rounded-md border border-line bg-iron-950 px-2 py-1.5 font-mono text-2xs text-ink placeholder:text-ink-faint focus:border-ember focus:outline-none"
        />
        <button type="submit" disabled={busy} className="btn-ghost">
          {busy ? <Spinner /> : "Save"}
        </button>
        {saved && url.trim() === saved && (
          <span className="font-mono text-2xs text-status-ok">saved</span>
        )}
      </form>
      {error && <p className="mt-1 text-2xs text-status-error">{error}</p>}
    </section>
  );
}
