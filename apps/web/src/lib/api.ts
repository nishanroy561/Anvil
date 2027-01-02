import type {
  AlertEvent,
  AlertComparison,
  AlertDelivery,
  AlertMetric,
  AlertRule,
  ApiKey,
  Dataset,
  DatasetImportResult,
  DatasetItem,
  DriftMode,
  EvalResult,
  EvalRun,
  FailureInboxPage,
  FeedbackTrendDay,
  GraderInfo,
  MetricsOverview,
  ModelUsageBreakdown,
  Monitor,
  MonitorSample,
  MonitorScoreSeries,
  ParetoRun,
  Project,
  Prompt,
  PromptContent,
  PromptVersion,
  PromptVersionSummary,
  RunComparison,
  SessionReplay,
  TraceDetail,
  TraceListPage,
  UsageSummary,
  UserOut,
} from "./types";

export interface ApiErrorField {
  path: string;
  message: string;
  type: string;
}

export class ApiError extends Error {
  status: number;
  code: string;
  fields: ApiErrorField[];

  constructor(status: number, code: string, message: string, fields: ApiErrorField[] = []) {
    super(message);
    this.status = status;
    this.code = code;
    this.fields = fields;
  }

  get fieldMessage(): string | null {
    return this.fields[0]?.message ?? null;
  }
}

async function requestResponse(path: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
    credentials: "same-origin",
  });

  if (!res.ok) {
    let code = "unknown";
    let message = `Request failed (${res.status})`;
    let fields: ApiErrorField[] = [];
    try {
      const body = await res.json();
      const detail = body?.error ?? body?.detail;
      if (typeof detail === "object" && detail !== null) {
        code = detail.code ?? code;
        message = detail.message ?? message;
        if (Array.isArray(detail.fields)) fields = detail.fields as ApiErrorField[];
      } else if (typeof detail === "string") {
        message = detail;
      }
    } catch {
      // non-JSON error body — keep the generic message
    }
    throw new ApiError(res.status, code, message, fields);
  }

  return res;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await requestResponse(path, init);
  return res.status === 204 ? undefined as T : res.json();
}

export const login = (email: string, password: string) =>
  request<UserOut>("/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });

export const signup = (email: string, password: string, orgName: string) =>
  request<UserOut>("/v1/auth/signup", {
    method: "POST",
    body: JSON.stringify({ email, password, org_name: orgName }),
  });

export const logout = () => request<void>("/v1/auth/logout", { method: "POST" });

export const me = () => request<UserOut>("/v1/auth/me");

export const listProjects = () => request<Project[]>("/v1/projects");

export const listApiKeys = (projectId: string) =>
  request<ApiKey[]>(`/v1/projects/${projectId}/api-keys`);

export const getUsage = (months = 12) =>
  request<UsageSummary>(`/v1/usage?months=${months}`);

export interface TraceFilters {
  q?: string;
  status?: string;
  name?: string;
  model?: string;
  /** "negative" | "positive" | "any" | "none" — end-user feedback on the trace. */
  feedback?: string;
  since?: string;
  until?: string;
  minLatencyMs?: number;
  metadataKey?: string;
  metadataValue?: string;
  cursor?: string;
  limit?: number;
}

function traceQueryString(f: TraceFilters): string {
  const params = new URLSearchParams();
  if (f.q) params.set("q", f.q);
  if (f.status) params.set("status", f.status);
  if (f.name) params.set("name", f.name);
  if (f.model) params.set("model", f.model);
  if (f.feedback) params.set("feedback", f.feedback);
  if (f.since) params.set("since", f.since);
  if (f.until) params.set("until", f.until);
  if (f.minLatencyMs) params.set("min_latency_ms", String(f.minLatencyMs));
  if (f.metadataKey && f.metadataValue) params.set(`metadata.${f.metadataKey}`, f.metadataValue);
  if (f.cursor) params.set("cursor", f.cursor);
  if (f.limit) params.set("limit", String(f.limit));
  return params.toString();
}

export const listTraces = (projectId: string, filters: TraceFilters = {}) => {
  const qs = traceQueryString(filters);
  return request<TraceListPage>(`/v1/projects/${projectId}/traces${qs ? `?${qs}` : ""}`);
};

/** Export all matching traces, without the list's pagination parameters. */
export async function exportTraces(
  projectId: string,
  filters: TraceFilters,
  format: "jsonl" | "csv",
): Promise<Blob> {
  const query = new URLSearchParams(traceQueryString({ ...filters, cursor: undefined, limit: undefined }));
  query.set("format", format);
  const res = await requestResponse(`/v1/projects/${encodeURIComponent(projectId)}/traces/export?${query}`);
  return res.blob();
}

export const getTrace = (traceId: string) => request<TraceDetail>(`/v1/traces/${traceId}`);

export const getSessionReplay = (projectId: string, sessionId: string) =>
  request<SessionReplay>(
    `/v1/projects/${projectId}/sessions/${encodeURIComponent(sessionId)}`,
  );

export const failureInbox = (projectId: string, limit = 50, offset = 0) =>
  request<FailureInboxPage>(
    `/v1/projects/${projectId}/failure-inbox?limit=${limit}&offset=${offset}`,
  );

export const feedbackTrend = (projectId: string, days = 30) =>
  request<{ days: FeedbackTrendDay[] }>(`/v1/projects/${projectId}/feedback/trend?days=${days}`);

export const listDatasets = (projectId: string) =>
  request<Dataset[]>(`/v1/projects/${projectId}/datasets`);

export const createDataset = (projectId: string, name: string, description?: string) =>
  request<Dataset>(`/v1/projects/${projectId}/datasets`, {
    method: "POST",
    body: JSON.stringify({ name, description: description || null }),
  });

export const cloneDataset = (projectId: string, datasetId: string, name?: string) =>
  request<Dataset>(`/v1/projects/${projectId}/datasets/${datasetId}/clone`, {
    method: "POST",
    body: JSON.stringify({ name }),
  });

export const getDataset = (datasetId: string) => request<Dataset>(`/v1/datasets/${datasetId}`);

export const deleteDataset = (datasetId: string) =>
  request<void>(`/v1/datasets/${datasetId}`, { method: "DELETE" });

export interface DatasetItemFilters {
  q?: string;
  edited?: boolean;
  limit?: number;
  offset?: number;
}

export const listDatasetItems = (datasetId: string, opts: DatasetItemFilters = {}) => {
  const params = new URLSearchParams();
  if (opts.q) params.set("q", opts.q);
  if (opts.edited !== undefined) params.set("edited", String(opts.edited));
  params.set("limit", String(opts.limit ?? 200));
  params.set("offset", String(opts.offset ?? 0));
  return request<{ items: DatasetItem[]; total: number }>(
    `/v1/datasets/${datasetId}/items?${params}`,
  );
};

export const addDatasetItems = (
  datasetId: string,
  items: { input?: unknown; expected_output?: unknown; metadata?: Record<string, unknown> }[],
) =>
  request<DatasetItem[]>(`/v1/datasets/${datasetId}/items`, {
    method: "POST",
    body: JSON.stringify({ items }),
  });

export function importDatasetItems(
  projectId: string,
  datasetId: string,
  file: File,
  format: "csv" | "jsonl",
  deduplicate: boolean,
) {
  const query = new URLSearchParams({ format, deduplicate: String(deduplicate) });
  return request<DatasetImportResult>(
    `/v1/projects/${projectId}/datasets/${datasetId}/items/import?${query}`,
    {
      method: "POST",
      headers: { "Content-Type": format === "csv" ? "text/csv" : "application/x-ndjson" },
      body: file,
    },
  );
}

export const updateDatasetItem = (
  itemId: string,
  patch: { input?: unknown; expected_output?: unknown },
) =>
  request<DatasetItem>(`/v1/dataset-items/${itemId}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });

export const deleteDatasetItem = (itemId: string) =>
  request<void>(`/v1/dataset-items/${itemId}`, { method: "DELETE" });

export const promoteTraces = (datasetId: string, traceIds: string[]) =>
  request<{ promoted: number; skipped: number }>(`/v1/datasets/${datasetId}/promote`, {
    method: "POST",
    body: JSON.stringify({ trace_ids: traceIds }),
  });

export const listPrompts = (projectId: string, includeArchived = false) =>
  request<Prompt[]>(`/v1/projects/${projectId}/prompts?include_archived=${includeArchived}`);

export const createPrompt = (
  projectId: string,
  body: { name: string; description: string | null } & PromptContent,
) =>
  request<Prompt>(`/v1/projects/${projectId}/prompts`, {
    method: "POST",
    body: JSON.stringify(body),
  });

export const getPrompt = (promptId: string) => request<Prompt>(`/v1/prompts/${promptId}`);

export const archivePrompt = (promptId: string) =>
  request<void>(`/v1/prompts/${promptId}`, { method: "DELETE" });

export const listPromptVersions = (promptId: string, offset = 0) =>
  request<{ items: PromptVersionSummary[]; total: number }>(
    `/v1/prompts/${promptId}/versions?offset=${offset}`,
  );

export const getPromptVersion = (promptId: string, version: number) =>
  request<PromptVersion>(`/v1/prompts/${promptId}/versions/${version}`);

export const createPromptVersion = (promptId: string, body: PromptContent) =>
  request<PromptVersion>(`/v1/prompts/${promptId}/versions`, {
    method: "POST",
    body: JSON.stringify(body),
  });

export const listGraders = () => request<GraderInfo[]>("/v1/graders");

export const listEvalRuns = (projectId: string, datasetId?: string) =>
  request<EvalRun[]>(
    `/v1/projects/${projectId}/eval-runs${datasetId ? `?dataset_id=${datasetId}` : ""}`,
  );

export const getEvalPareto = (
  projectId: string,
  datasetId: string,
  grader?: string,
  signal?: AbortSignal,
) => {
  const params = new URLSearchParams({ dataset_id: datasetId });
  if (grader) params.set("grader", grader);
  return request<ParetoRun[]>(`/v1/projects/${projectId}/evals/pareto?${params}`, { signal });
};

export const getEvalRun = (runId: string) => request<EvalRun>(`/v1/eval-runs/${runId}`);

export const getEvalResults = (runId: string, limit = 200, offset = 0) =>
  request<{ items: EvalResult[]; total: number }>(
    `/v1/eval-runs/${runId}/results?limit=${limit}&offset=${offset}`,
  );

export const createEvalRun = (body: {
  dataset_id: string;
  prompt_version_id?: string;
  name: string;
  target: { mode: "rescore" | "generate"; model?: string; prompt?: string };
  graders: { name: string; config: Record<string, unknown> }[];
}) => request<EvalRun>("/v1/eval-runs", { method: "POST", body: JSON.stringify(body) });

export const cancelEvalRun = (runId: string) =>
  request<EvalRun>(`/v1/eval-runs/${runId}/cancel`, { method: "POST" });

export type ClusterBy = "session_id" | "cluster_id";

export const compareEvalRuns = (a: string, b: string, clusterBy?: ClusterBy) => {
  const params = new URLSearchParams({ a, b });
  if (clusterBy) params.set("cluster_by", clusterBy);
  return request<RunComparison>(`/v1/eval-runs/compare?${params}`);
};

export const listEvalMatrixRuns = (projectId: string, datasetId: string, signal?: AbortSignal) => {
  const params = new URLSearchParams({
    dataset_id: datasetId, completed_only: "true", include_readiness: "true", include_grader_mean: "true", limit: "200",
  });
  return request<EvalRun[]>(`/v1/projects/${projectId}/eval-runs?${params}`, { signal });
};

export const modelUsageBreakdown = (
  projectId: string,
  opts: { since?: string; until?: string } = {},
) => {
  const params = new URLSearchParams();
  if (opts.since) params.set("since", opts.since);
  if (opts.until) params.set("until", opts.until);
  const qs = params.toString();
  return request<ModelUsageBreakdown>(
    `/v1/projects/${projectId}/usage/by-model${qs ? `?${qs}` : ""}`,
  );
};

export const metricsOverview = (projectId: string, opts: { since?: string; interval?: "hour" | "day" } = {}) => {
  const params = new URLSearchParams();
  if (opts.since) params.set("since", opts.since);
  if (opts.interval) params.set("interval", opts.interval);
  const qs = params.toString();
  return request<MetricsOverview>(`/v1/projects/${projectId}/metrics/overview${qs ? `?${qs}` : ""}`);
};

export const listMonitors = (projectId: string) =>
  request<Monitor[]>(`/v1/projects/${projectId}/monitors`);

export const createMonitor = (
  projectId: string,
  body: {
    name: string;
    sample_rate: number;
    schedule_cron: string;
    graders: { name: string; config: Record<string, unknown> }[];
    anchor_dataset_id?: string | null;
    anchor_cadence_minutes?: number | null;
    drift_mode?: DriftMode;
  },
) =>
  request<Monitor>(`/v1/projects/${projectId}/monitors`, {
    method: "POST",
    body: JSON.stringify(body),
  });

export const updateMonitor = (
  monitorId: string,
  body: Partial<{
    name: string;
    sample_rate: number;
    schedule_cron: string;
    enabled: boolean;
    graders: { name: string; config: Record<string, unknown> }[];
  }>,
) => request<Monitor>(`/v1/monitors/${monitorId}`, { method: "PATCH", body: JSON.stringify(body) });

export const deleteMonitor = (monitorId: string) =>
  request<void>(`/v1/monitors/${monitorId}`, { method: "DELETE" });

export const monitorScores = (monitorId: string, days = 14) =>
  request<MonitorScoreSeries>(`/v1/monitors/${monitorId}/scores?days=${days}`);

export const monitorSamples = (monitorId: string, limit = 50) =>
  request<MonitorSample[]>(`/v1/monitors/${monitorId}/samples?limit=${limit}`);

export const listAlertRules = (projectId: string) =>
  request<AlertRule[]>(`/v1/projects/${projectId}/alert-rules`);

export const createAlertRule = (
  projectId: string,
  body: {
    name: string;
    metric: AlertMetric;
    comparison: AlertComparison;
    threshold: number;
    window_minutes: number;
  },
) =>
  request<AlertRule>(`/v1/projects/${projectId}/alert-rules`, {
    method: "POST",
    body: JSON.stringify(body),
  });

export const updateAlertRule = (ruleId: string, body: Partial<AlertRule>) =>
  request<AlertRule>(`/v1/alert-rules/${ruleId}`, { method: "PATCH", body: JSON.stringify(body) });

export const deleteAlertRule = (ruleId: string) =>
  request<void>(`/v1/alert-rules/${ruleId}`, { method: "DELETE" });

export const listAlertEvents = (projectId: string, activeOnly = false) =>
  request<AlertEvent[]>(
    `/v1/projects/${projectId}/alert-events${activeOnly ? "?active=true" : ""}`,
  );

export const listAlertDeliveries = (projectId: string, eventId: string) =>
  request<AlertDelivery[]>(`/v1/projects/${projectId}/alert-events/${eventId}/deliveries`);

export const getAlertWebhook = (projectId: string) =>
  request<{ alert_webhook_url: string | null }>(`/v1/projects/${projectId}/alert-webhook`);

export type ChannelTestResult = {
  delivered: boolean;
  status_code: number | null;
  error: string | null;
  payload: Record<string, unknown>;
};

export const testAlertChannel = (projectId: string, channelId: string) =>
  request<ChannelTestResult>(`/v1/projects/${projectId}/alert-channels/${channelId}/test`, {
    method: "POST",
  });

export const setAlertWebhook = (projectId: string, url: string | null) =>
  request<{ alert_webhook_url: string | null }>(`/v1/projects/${projectId}/alert-webhook`, {
    method: "PATCH",
    body: JSON.stringify({ alert_webhook_url: url }),
  });
