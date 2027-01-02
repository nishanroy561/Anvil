export type TraceStatus = "ok" | "error" | "in_progress" | "abandoned";
export type SpanType =
  | "llm"
  | "retrieval"
  | "tool"
  | "embedding"
  | "chain"
  | "custom"
  | "agent"
  | "handoff"
  | "guardrail";

export interface UserOut {
  id: string;
  email: string;
  org_id: string;
}

export interface Project {
  id: string;
  name: string;
  slug: string;
  created_at: string;
}

export type ApiKeyScope = "ingest" | "read" | "full";

export interface ApiKey {
  id: string;
  key_prefix: string;
  name: string;
  scope: ApiKeyScope;
  expires_at: string | null;
  created_at: string;
  revoked_at: string | null;
}

export interface FeedbackCounts {
  negative: number;
  positive: number;
}

export interface FeedbackEvent {
  id: string;
  trace_id: string;
  rating: number;
  comment: string | null;
  user_ref: string | null;
  created_at: string;
}

export interface TraceSummary {
  id: string;
  project_id: string;
  name: string;
  status: TraceStatus;
  model: string | null;
  latency_ms: number | null;
  total_tokens_in: number | null;
  total_tokens_out: number | null;
  total_cost_usd: number | null;
  session_id: string | null;
  user_ref: string | null;
  metadata: Record<string, unknown> | null;
  started_at: string;
  ended_at: string | null;
  feedback: FeedbackCounts;
}

export interface TraceListPage {
  items: TraceSummary[];
  next_cursor: string | null;
}

export interface Span {
  id: string;
  trace_id: string;
  parent_span_id: string | null;
  name: string;
  type: SpanType;
  status: TraceStatus;
  input: unknown;
  output: unknown;
  attributes: Record<string, unknown> | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_usd: number | null;
  error: string | null;
  started_at: string;
  ended_at: string | null;
}

export interface TraceDetail extends TraceSummary {
  input: unknown;
  output: unknown;
  spans: Span[];
  feedback_events: FeedbackEvent[];
}

interface SessionTurn extends TraceSummary {
  input: unknown;
  output: unknown;
}

export interface SessionReplay {
  project_id: string;
  session_id: string;
  turn_count: number;
  total_cost_usd: number;
  total_latency_ms: number;
  total_tokens_in: number;
  total_tokens_out: number;
  error_count: number;
  feedback_negative: number;
  feedback_positive: number;
  started_at: string | null;
  ended_at: string | null;
  turns: SessionTurn[];
}

export interface FailureInboxItem {
  trace: TraceSummary;
  feedback: FeedbackEvent[];
  latest_feedback_at: string;
}

export interface FailureInboxPage {
  items: FailureInboxItem[];
  total: number;
}

export interface FeedbackTrendDay {
  date: string;
  positive: number;
  negative: number;
  total: number;
  approval_rate: number | null;
}

interface UsageMonth {
  month: string;
  traces_ingested: number;
  eval_items: number;
  storage_bytes: number | null;
  updated_at: string | null;
}

export interface UsageSummary {
  months: UsageMonth[];
  retention_days: number | null;
  current_month: UsageMonth | null;
}

interface ModelUsage {
  model: string | null;
  trace_count: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
}

export interface ModelUsageBreakdown {
  models: ModelUsage[];
  since: string;
  until: string | null;
}

interface TimeBucket {
  bucket: string;
  traces: number;
  errors: number;
  cost_usd: number;
  tokens_in: number;
  tokens_out: number;
  feedback_negative: number;
  feedback_positive: number;
}

export interface MetricsOverview {
  total_traces: number;
  error_rate: number;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  total_cost_usd: number;
  total_tokens_in: number;
  total_tokens_out: number;
  total_feedback_negative: number;
  total_feedback_positive: number;
  interval: "hour" | "day";
  buckets: TimeBucket[];
}

export interface Dataset {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  created_at: string;
  item_count: number;
}

export interface DatasetItem {
  id: string;
  dataset_id: string;
  input: unknown;
  expected_output: unknown;
  metadata: Record<string, unknown> | null;
  source_trace_id: string | null;
}

export interface DatasetImportResult {
  imported: number;
  duplicates: number;
  errors: Array<{ row: number; message: string }>;
}

export interface PromptContent {
  system_template: string | null;
  user_template: string;
  config: { model: string | null; temperature: number | null; max_tokens: number | null };
}

export interface Prompt {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  latest_version: number;
  created_at: string;
  archived_at: string | null;
}

export interface PromptVersionSummary {
  id: string;
  template_id: string;
  version: number;
  config: PromptContent["config"];
  created_at: string;
}

export type PromptVersion = PromptVersionSummary & PromptContent;

export type EvalRunStatus = "queued" | "running" | "completed" | "failed" | "cancelled";

interface EvalWarning {
  code: string;
  grader: string;
  message: string;
}

interface GraderSummary {
  length_score_correlation?: number | null;
  verbosity_bias?: boolean;
  mean: number | null;
  ci?: [number, number] | null;
  pass_rate: number | null;
  scored_items: number;
  errored_items: number;
  tautological_items?: number;
}

interface EvalRunSummary {
  warnings?: EvalWarning[];
  graders: Record<string, GraderSummary>;
  total_items: number;
  failed_items: number;
  total_cost_usd: number;
  mean_latency_ms: number | null;
  p95_latency_ms: number | null;
  /** Only on runs with the cache on. Costs and latencies include what cached calls took at first. */
  cache_hits?: number;
  cache_misses?: number;
  cache_saved_usd?: number;
}

export interface EvalReadiness {
  score: number | null;
  dimensions: Record<"quality" | "latency" | "cost" | "reliability", {
    value: number | null;
    budget: number | null;
    score: number | null;
    weight: number;
    over_budget: boolean;
  }>;
}

export interface EvalRun {
  id: string;
  project_id: string;
  dataset_id: string;
  prompt_version_id: string | null;
  prompt_version: { id: string; template_id: string; name: string; version: number } | null;
  name: string;
  status: EvalRunStatus;
  target_config: {
    mode: string;
    model?: string | null;
    prompt?: string | null;
    /** Only on runs made from a saved prompt version. */
    system?: string | null;
    temperature?: number | null;
    max_tokens?: number | null;
    use_cache?: boolean;
  } | null;
  grader_config: { graders: { name: string; config: Record<string, unknown> }[] } | null;
  progress: number;
  total: number;
  summary: EvalRunSummary | null;
  readiness?: EvalReadiness | null;
  grader_mean?: number | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface ParetoRun {
  id: string;
  name: string | null;
  quality: number | null;
  p95_latency_ms: number | null;
  mean_cost_usd: number | null;
  is_pareto_optimal: boolean;
}

export interface EvalResult {
  id: string;
  run_id: string;
  item_id: string;
  output: unknown;
  scores: Record<
    string,
    { score?: number; detail?: Record<string, unknown>; error?: string; tautological?: boolean }
  > | null;
  judge_reasoning: Record<string, string> | null;
  latency_ms: number | null;
  cost_usd: number | null;
  error: string | null;
}

type InconclusiveReason =
  | "no_paired_scores"
  | "tautological"
  | "insufficient_data"
  | "ci_contains_zero";

export interface GraderComparison {
  grader: string;
  n: number;
  cluster_count?: number | null;
  mean_a: number | null;
  mean_b: number | null;
  delta: number | null;
  ci: [number, number] | null;
  p_value: number | null;
  significant: boolean;
  verdict: "improved" | "regressed" | "inconclusive";
  reason: InconclusiveReason | null;
  tautological_pairs: number;
  /** Smallest true delta that `n` items find 80% of the time. Null when unknown. */
  mde_80?: number | null;
  /** Paired items needed to find a true delta of 0.05 with 80% power. */
  required_n?: number | null;
  /** `n / required_n`. Below 1, the comparison is under-resolved. */
  resolution_ratio?: number | null;
}

export interface RunComparison {
  warnings?: (EvalWarning & { run_id: string })[];
  run_a: { id: string; name: string | null; total_items: number };
  run_b: { id: string; name: string | null; total_items: number };
  compared_items: number;
  partial: boolean;
  graders: GraderComparison[];
  latency: {
    a: number | null;
    b: number | null;
    delta: number | null;
    p95_a: number | null;
    p95_b: number | null;
    p95_delta: number | null;
  };
  cost: {
    a: number;
    b: number;
    delta: number | null;
    mean_a: number | null;
    mean_b: number | null;
  };
}

export interface GraderInfo {
  name: string;
  kind: "deterministic" | "judge";
  description: string;
  source?: "builtin" | "plugin";
  available?: boolean;
  unavailable_reason?: string | null;
  config_schema: {
    type: "object";
    properties?: Record<
      string,
      {
        type?: string;
        title?: string;
        description?: string;
        enum?: string[];
        default?: unknown;
        minimum?: number;
        maximum?: number;
        items?: { type?: string };
      }
    >;
    required?: string[];
  };
}

export interface TruncationMarker {
  anvil_truncated: true;
  original_bytes?: number;
  preview?: string;
}

export function isTruncationMarker(v: unknown): v is TruncationMarker {
  return typeof v === "object" && v !== null && (v as Record<string, unknown>).anvil_truncated === true;
}

export type DriftMode = "threshold" | "e_process";

export interface Monitor {
  id: string;
  project_id: string;
  name: string;
  sample_rate: number;
  schedule_cron: string;
  grader_config: { graders: { name: string; config: Record<string, unknown> }[] } | null;
  enabled: boolean;
  last_run_at: string | null;
  created_at: string;
  anchor_dataset_id: string | null;
  anchor_cadence_minutes: number | null;
  drift_mode: DriftMode;
}

export interface MonitorSample {
  id: string;
  monitor_id: string;
  trace_id: string;
  scores: Record<string, { score?: number; detail?: Record<string, unknown>; error?: string }> | null;
  created_at: string;
}

interface ScoreBucket {
  bucket: string;
  mean_score: number | null;
  samples: number;
}

export interface MonitorScoreSeries {
  buckets: ScoreBucket[];
  graders: string[];
}

export type AlertMetric = "error_rate" | "cost" | "latency_p95" | "eval_score";
export type AlertComparison = "gt" | "lt" | "gte" | "lte";

export interface AlertRule {
  id: string;
  project_id: string;
  name: string;
  metric: AlertMetric;
  comparison: AlertComparison;
  threshold: number;
  window_minutes: number;
  enabled: boolean;
  created_at: string;
}

export interface AlertDelivery {
  id: string;
  channel: string;
  kind: "fired" | "resolved";
  attempt: number;
  ok: boolean;
  status_code: number | null;
  error: string | null;
  attempted_at: string;
}

export interface AlertEvent {
  id: string;
  rule_id: string;
  rule_name: string | null;
  metric: string | null;
  fired_at: string;
  value: number;
  resolved_at: string | null;
  notified: boolean;
}
