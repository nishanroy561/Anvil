type Props = {
  metadata?: Record<string, unknown> | null;
  template?: string;
};

export function OtelTraceLink({
  metadata,
  template = process.env.NEXT_PUBLIC_OTEL_TRACE_URL_TEMPLATE,
}: Props) {
  const otel = metadata?.otel;

  if (
    !template?.includes("{trace_id}") ||
    !otel ||
    typeof otel !== "object" ||
    !("trace_id" in otel) ||
    typeof otel.trace_id !== "string" ||
    !otel.trace_id.trim()
  ) {
    return null;
  }

  let url: URL;
  try {
    url = new URL(
      template.split("{trace_id}").join(encodeURIComponent(otel.trace_id)),
    );
  } catch {
    return null;
  }

  if (
    !["http:", "https:"].includes(url.protocol) ||
    url.username ||
    url.password
  ) {
    return null;
  }

  return (
    <a
      href={url.href}
      target="_blank"
      rel="noopener noreferrer"
      className="btn-ghost"
    >
      Open in Tempo / Grafana
    </a>
  );
}
