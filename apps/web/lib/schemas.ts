import { z } from "zod";

export const MeSchema = z.object({
  user: z.object({ id: z.string(), email: z.string(), display_name: z.string() }),
  active_workspace_id: z.string().nullable(),
  workspaces: z.array(
    z.object({ id: z.string(), name: z.string(), slug: z.string(), role: z.string() }),
  ),
  csrf_token: z.string().nullable(),
  demo_mode: z.boolean(),
  github_mode: z.string().default("local"),
  capabilities: z.object({
    can_review: z.boolean(),
    can_publish: z.boolean(),
    can_manage_policy: z.boolean(),
    read_only_token: z.boolean(),
  }),
});
export type Me = z.infer<typeof MeSchema>;

export const RepositorySchema = z.object({
  id: z.string(),
  slug: z.string(),
  name: z.string(),
  source: z.string(),
  connection_status: z.string(),
  language_mix: z.record(z.string(), z.number()),
  enabled: z.boolean(),
  settings: z.object({
    auto_review: z.boolean().optional(),
    notify_on_complete: z.boolean().optional(),
    publish_enabled: z.boolean().optional(),
  }),
  installation_state: z.string().nullable(),
  policy_revision: z.number().nullable(),
  last_review: z
    .object({
      id: z.string(),
      status: z.string(),
      gate_state: z.string().nullable(),
      head_sha: z.string(),
      created_at: z.string(),
      completed_at: z.string().nullable(),
    })
    .nullable(),
  last_synced_at: z.string().nullable(),
});
export type Repository = z.infer<typeof RepositorySchema>;

export const RepositoryListSchema = z.object({
  items: z.array(RepositorySchema),
  total: z.number(),
  page: z.number(),
  limit: z.number(),
  has_next: z.boolean(),
});

export const PullRequestSchema = z.object({
  id: z.string(),
  repository_id: z.string(),
  number: z.number(),
  title: z.string(),
  author: z.string(),
  branch: z.string(),
  base_sha: z.string(),
  head_sha: z.string(),
  state: z.string(),
  is_draft: z.boolean(),
  latest_review_id: z.string().nullable(),
  latest_review_status: z.string().nullable(),
  latest_gate_state: z.string().nullable(),
  finding_counts: z.record(z.string(), z.number()),
  updated_at: z.string(),
});
export type PullRequest = z.infer<typeof PullRequestSchema>;

export const PullRequestListSchema = z.object({
  items: z.array(PullRequestSchema),
  total: z.number(),
  page: z.number(),
  limit: z.number(),
  has_next: z.boolean(),
});

export const ScannerRunSchema = z.object({
  id: z.string(),
  adapter: z.string(),
  adapter_version: z.string(),
  status: z.string(),
  elapsed_ms: z.number(),
  error_code: z.string().nullable(),
  coverage: z.record(z.string(), z.unknown()),
  finding_count: z.number(),
  diagnostics: z.array(z.string()),
});

export const AgentRunSchema = z.object({
  id: z.string(),
  agent: z.string(),
  status: z.string(),
  model: z.string(),
  model_digest: z.string(),
  prompt_version: z.string(),
  prompt_hash: z.string().default(""),
  token_estimate: z.number(),
  input_token_estimate: z.number().default(0),
  output_token_estimate: z.number().default(0),
  schema_failure_count: z.number().default(0),
  validation_error_count: z.number().default(0),
  elapsed_ms: z.number(),
  candidate_count: z.number(),
  error_code: z.string().nullable(),
});

export const ReviewRunSchema = z.object({
  id: z.string(),
  repository_id: z.string(),
  pull_request_id: z.string(),
  head_sha: z.string(),
  base_sha: z.string(),
  status: z.string(),
  attempt: z.number(),
  source: z.string(),
  policy_id: z.string().nullable(),
  policy_digest: z.string(),
  analyzer_config_version: z.string(),
  gate_state: z.string().nullable(),
  gate_reason: z.string().nullable(),
  summary: z.string().nullable(),
  progress: z.record(z.string(), z.unknown()),
  coverage: z.record(z.string(), z.unknown()),
  error_code: z.string().nullable(),
  error_message: z.string().nullable(),
  stale: z.boolean(),
  is_stale: z.boolean(),
  created_at: z.string(),
  started_at: z.string().nullable(),
  completed_at: z.string().nullable(),
  cancelled_at: z.string().nullable(),
  pull_request: z.object({
    id: z.string(),
    number: z.number(),
    title: z.string(),
    author: z.string(),
    branch: z.string(),
    head_sha: z.string(),
    base_sha: z.string(),
    state: z.string(),
  }),
  repository: z.object({ id: z.string(), slug: z.string(), name: z.string(), source: z.string() }),
  scanners: z.array(ScannerRunSchema),
  agents: z.array(AgentRunSchema),
  previous_runs: z.array(
    z.object({
      id: z.string(),
      head_sha: z.string(),
      status: z.string(),
      attempt: z.number(),
      gate_state: z.string().nullable(),
      created_at: z.string(),
      completed_at: z.string().nullable(),
    }),
  ),
});
export type ReviewRun = z.infer<typeof ReviewRunSchema>;

export const ReviewFilesSchema = z.object({
  items: z.array(
    z.object({
      file_id: z.string(),
      path: z.string(),
      old_path: z.string().nullable(),
      new_path: z.string().nullable(),
      status: z.string(),
      is_binary: z.boolean(),
      is_truncated: z.boolean(),
      additions: z.number(),
      deletions: z.number(),
      hunks: z.number(),
      language: z.string(),
    }),
  ),
  total: z.number(),
  page: z.number(),
  limit: z.number(),
  has_next: z.boolean(),
});

export const DiffLineSchema = z.object({
  kind: z.enum(["add", "del", "context"]),
  old_line: z.number().nullable(),
  new_line: z.number().nullable(),
  content: z.string(),
});

export const ReviewFileDetailSchema = z.object({
  file_id: z.string(),
  path: z.string(),
  old_path: z.string().nullable(),
  new_path: z.string().nullable(),
  status: z.string(),
  language: z.string(),
  is_binary: z.boolean(),
  is_truncated: z.boolean(),
  additions: z.number(),
  deletions: z.number(),
  hunks: z.array(
    z.object({
      old_start: z.number(),
      old_count: z.number(),
      new_start: z.number(),
      new_count: z.number(),
      section: z.string(),
      lines: z.array(DiffLineSchema),
    }),
  ),
  new_content: z.string().nullable(),
  old_content: z.string().nullable(),
  content_truncated: z.boolean(),
});
export type ReviewFileDetail = z.infer<typeof ReviewFileDetailSchema>;

export const FindingSchema = z.object({
  id: z.string(),
  run_id: z.string(),
  fingerprint: z.string(),
  path: z.string(),
  symbol: z.string(),
  start_line: z.number(),
  end_line: z.number(),
  old_start_line: z.number().nullable(),
  old_end_line: z.number().nullable(),
  side: z.string(),
  category: z.string(),
  severity: z.string(),
  rule_id: z.string(),
  source: z.string(),
  sources: z.array(z.string()),
  confidence: z.string(),
  title: z.string(),
  message: z.string(),
  evidence: z.string(),
  evidence_digest: z.string(),
  suggestion: z.string(),
  provenance: z.array(z.record(z.string(), z.unknown())),
  status: z.string(),
  is_contextual: z.boolean(),
  anchorable: z.boolean(),
  created_at: z.string(),
  updated_at: z.string(),
});
export type Finding = z.infer<typeof FindingSchema>;

export const FindingListSchema = z.object({
  items: z.array(FindingSchema),
  total: z.number(),
  page: z.number(),
  limit: z.number(),
  has_next: z.boolean(),
  summary: z.record(z.string(), z.number()),
});

export const DecisionSchema = z.object({
  finding_id: z.string(),
  status: z.string(),
  run_gate_state: z.string().nullable(),
  run_gate_reason: z.string().nullable(),
});

export const PublicationSchema = z.object({
  id: z.string(),
  run_id: z.string(),
  state: z.string(),
  head_sha: z.string(),
  selected_fingerprints: z.array(z.string()),
  idempotency_key: z.string(),
  preview_digest: z.string(),
  marker: z.string(),
  remote_review_id: z.string().nullable(),
  remote_url: z.string().nullable(),
  error_code: z.string().nullable(),
  error_message: z.string().nullable(),
  attempts: z.number(),
  created_at: z.string(),
  updated_at: z.string(),
  published_at: z.string().nullable(),
});
export type Publication = z.infer<typeof PublicationSchema>;

export const PublicationListSchema = z.object({ items: z.array(PublicationSchema) });

export const PublicationPreviewSchema = z.object({
  preview_token: z.string(),
  expires_at: z.number(),
  run_id: z.string(),
  head_sha: z.string(),
  repository_id: z.string(),
  repository_slug: z.string(),
  pull_request_number: z.number(),
  selected_fingerprints: z.array(z.string()),
  selected_count: z.number(),
  inline_comments: z.array(
    z.object({
      path: z.string(),
      line: z.number(),
      side: z.string(),
      body: z.string(),
      fingerprint: z.string(),
    }),
  ),
  inline_count: z.number(),
  summary_count: z.number(),
  summary_body: z.string(),
  destination: z.string(),
  warnings: z.array(z.string()),
  demonstration_blocked: z.boolean(),
});
export type PublicationPreview = z.infer<typeof PublicationPreviewSchema>;

export const PolicySchema = z.object({
  repository_id: z.string(),
  revision: z.number(),
  policy: z.object({
    required_scanners_by_language: z.record(z.string(), z.array(z.string())),
    blocking_severities: z.array(z.string()),
    blocking_rule_ids: z.array(z.string()),
    human_confirmed_ai_blocks: z.boolean(),
    excluded_paths: z.array(z.string()),
    severity_overrides: z.record(z.string(), z.string()),
    max_inline_comments: z.number(),
    ai_enabled: z.boolean(),
    custom_rules: z.array(z.record(z.string(), z.unknown())),
    retention_days: z.number(),
  }),
  digest: z.string(),
  created_by: z.string().nullable(),
  created_at: z.string(),
});
export type Policy = z.infer<typeof PolicySchema>;

export const AnalyticsSchema = z.object({
  generated_at: z.string(),
  demo_mode: z.boolean(),
  totals: z.object({
    reviews: z.number(),
    active_reviews: z.number(),
    completed_reviews: z.number(),
    partial_reviews: z.number(),
    failed_reviews: z.number(),
    repositories: z.number(),
    pull_requests: z.number(),
    open_findings: z.number(),
    publications: z.number(),
    published_publications: z.number(),
  }),
  findings_by_severity: z.record(z.string(), z.number()),
  gate_states: z.record(z.string(), z.number()),
  review_duration_ms: z.object({
    count: z.number(),
    avg: z.number().nullable(),
    p50: z.number().nullable(),
    p95: z.number().nullable(),
    max: z.number().nullable(),
  }),
  scanner_availability: z.array(
    z.object({
      adapter: z.string(),
      status: z.string(),
      adapter_version: z.string(),
      last_run_at: z.string(),
      finding_count: z.number(),
      error_code: z.string().nullable(),
    }),
  ),
  llm_availability: z.object({
    configured_provider: z.string(),
    configured_model: z.string(),
    status: z.string(),
    latest_agent_runs: z.array(
      z.object({
        agent: z.string(),
        status: z.string(),
        model: z.string(),
        error_code: z.string().nullable(),
        created_at: z.string(),
      }),
    ),
  }),
  coverage: z.object({
    files_changed_total: z.number(),
    files_scanned_total: z.number(),
    excluded_files_total: z.number(),
    rejected_candidates_total: z.number(),
    completed_runs_in_window: z.number(),
    partial_runs_in_window: z.number(),
    failure_breakdown: z.record(z.string(), z.number()),
  }),
  recent_reviews: z.array(z.record(z.string(), z.unknown())),
});
export type Analytics = z.infer<typeof AnalyticsSchema>;

export const EvaluationSchema = z.object({
  id: z.string(),
  dataset_version: z.string(),
  fixture_set_digest: z.string(),
  model_provider: z.string(),
  model_name: z.string(),
  config: z.record(z.string(), z.unknown()),
  metrics: z.record(z.string(), z.unknown()),
  status: z.string(),
  created_at: z.string(),
  synthetic: z.boolean(),
});
export type Evaluation = z.infer<typeof EvaluationSchema>;

export const EvaluationListSchema = z.object({ items: z.array(EvaluationSchema) });

export const DemoImportResponseSchema = z.object({
  repository_id: z.string(),
  pull_request_id: z.string(),
  review_run_id: z.string(),
  head_sha: z.string(),
  changed_files: z.number(),
  warnings: z.array(z.string()),
});

export const GitHubStatusSchema = z.object({
  mode: z.string(),
  github_enabled: z.boolean(),
  publishing_enabled: z.boolean(),
  read_only: z.boolean(),
  allowlist_configured: z.boolean(),
  allowed_repositories: z.array(z.string()),
  repository_count: z.number(),
  installations: z.array(
    z.object({
      github_installation_id: z.number(),
      account_login: z.string(),
      state: z.string(),
      repository_count: z.number(),
    }),
  ),
});
export type GitHubStatus = z.infer<typeof GitHubStatusSchema>;

export const IncidentSummarySchema = z.object({
  id: z.string(),
  title: z.string(),
  service: z.string(),
  severity: z.string(),
  status: z.string(),
  dedupe_key: z.string(),
  alert_count: z.number(),
  first_seen_at: z.string(),
  last_seen_at: z.string(),
  resolved_at: z.string().nullable(),
  analysis_meta: z.record(z.string(), z.unknown()).default({}),
  created_at: z.string(),
});
export const IncidentListSchema = z.object({ items: z.array(IncidentSummarySchema) });
export type IncidentSummary = z.infer<typeof IncidentSummarySchema>;

export const IncidentDetailSchema = z.object({
  id: z.string(),
  title: z.string(),
  service: z.string(),
  severity: z.string(),
  status: z.string(),
  dedupe_key: z.string(),
  alert_count: z.number(),
  first_seen_at: z.string(),
  last_seen_at: z.string(),
  resolved_at: z.string().nullable(),
  labels: z.record(z.string(), z.unknown()).default({}),
  annotations: z.record(z.string(), z.unknown()).default({}),
  analysis_meta: z.record(z.string(), z.unknown()).default({}),
  approval_state: z.string(),
  alerts: z.array(z.record(z.string(), z.unknown())).default([]),
  evidence: z.array(z.record(z.string(), z.unknown())).default([]),
  hypotheses: z.array(z.record(z.string(), z.unknown())).default([]),
  limitations: z.array(z.string()).default([]),
  ai_status: z.string(),
  ai_reason: z.string().default(""),
  telemetry_status: z.string(),
  approval_required: z.boolean(),
  auto_remediation: z.boolean(),
});
export type IncidentDetail = z.infer<typeof IncidentDetailSchema>;
