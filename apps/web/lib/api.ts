import type { ZodType } from "zod";

import {
  AnalyticsSchema,
  DecisionSchema,
  DemoImportResponseSchema,
  EvaluationListSchema,
  EvaluationSchema,
  FindingListSchema,
  FindingSchema,
  GitHubStatusSchema,
  IncidentDetailSchema,
  IncidentListSchema,
  MeSchema,
  PolicySchema,
  PublicationListSchema,
  PublicationPreviewSchema,
  PublicationSchema,
  PullRequestListSchema,
  RepositoryListSchema,
  RepositorySchema,
  ReviewFileDetailSchema,
  ReviewFilesSchema,
  ReviewRunSchema,
  type Analytics,
  type Evaluation,
  type Finding,
  type GitHubStatus,
  type IncidentDetail,
  type IncidentSummary,
  type Me,
  type Policy,
  type Publication,
  type PublicationPreview,
  type PullRequest,
  type Repository,
  type ReviewFileDetail,
  type ReviewRun,
} from "@/lib/schemas";

export class ApiError extends Error {
  status: number;
  code: string;
  requestId: string;
  details: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId = "",
    details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

function getCookie(name: string): string {
  if (typeof document === "undefined") return "";
  const prefix = `${name}=`;
  const value = document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(prefix));
  return value ? decodeURIComponent(value.slice(prefix.length)) : "";
}

interface RequestOptions {
  body?: unknown;
  schema?: ZodType;
  retryAuth?: boolean;
  headers?: Record<string, string>;
}

async function safeJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

async function request<T>(
  method: string,
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...(options.headers ?? {}) };
  const upper = method.toUpperCase();
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (upper !== "GET" && upper !== "HEAD") {
    const csrf = getCookie("rl_csrf");
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      credentials: "include",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "network_error", "The ReviewLens API is unreachable.");
  }
  if (response.status === 401 && options.retryAuth && !path.startsWith("/api/v1/auth/")) {
    const csrf = getCookie("rl_csrf");
    const refreshed = await fetch("/api/v1/auth/refresh", {
      method: "POST",
      credentials: "include",
      headers: csrf ? { "X-CSRF-Token": csrf } : {},
    }).catch(() => null);
    if (refreshed && refreshed.ok) {
      return request<T>(method, path, { ...options, retryAuth: false });
    }
  }
  const payload = await safeJson(response);
  if (!response.ok) {
    const errorObj =
      payload && typeof payload === "object" && "error" in payload
        ? (payload as { error?: { code?: string; message?: string; request_id?: string; details?: Record<string, unknown> } }).error
        : undefined;
    throw new ApiError(
      response.status,
      errorObj?.code ?? "http_error",
      errorObj?.message ?? `Request failed with HTTP ${response.status}`,
      errorObj?.request_id ?? response.headers.get("x-request-id") ?? "",
      errorObj?.details ?? {},
    );
  }
  if (options.schema) {
    return options.schema.parse(payload) as T;
  }
  return payload as T;
}

function queryString(params: Record<string, string | number | boolean | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
  getMe: () => request<Me>("GET", "/api/v1/me", { schema: MeSchema, retryAuth: true }),
  async login(email: string, password: string): Promise<Me> {
    return request<Me>("POST", "/api/v1/auth/login", {
      body: { email, password },
      schema: MeSchema,
    });
  },
  logout: () => request<{ status: string }>("POST", "/api/v1/auth/logout"),
  switchWorkspace: (workspaceId: string) =>
    request<Me>("POST", "/api/v1/auth/session/workspace", {
      body: { workspace_id: workspaceId },
      schema: MeSchema,
    }),
  getRepositories: (params: { page?: number; limit?: number } = {}) =>
    request<{ items: Repository[]; total: number; page: number; limit: number; has_next: boolean }>(
      "GET",
      `/api/v1/repositories${queryString(params)}`,
      { schema: RepositoryListSchema, retryAuth: true },
    ),
  getRepositoryPullRequests: (
    repositoryId: string,
    params: { page?: number; limit?: number; state?: string; sort?: string; order?: string } = {},
  ) =>
    request<{ items: PullRequest[]; total: number; page: number; limit: number; has_next: boolean }>(
      "GET",
      `/api/v1/repositories/${repositoryId}/pull-requests${queryString(params)}`,
      { schema: PullRequestListSchema, retryAuth: true },
    ),
  requestReview: (pullRequestId: string, forceNew = false, idempotencyKey?: string) =>
    request<{ review_run_id: string; status: string; idempotent: boolean; head_sha: string }>(
      "POST",
      `/api/v1/pull-requests/${pullRequestId}/reviews`,
      {
        body: { force_new: forceNew },
        headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {},
      },
    ),
  getReview: (reviewId: string) =>
    request<ReviewRun>("GET", `/api/v1/reviews/${reviewId}`, {
      schema: ReviewRunSchema,
      retryAuth: true,
    }),
  getReviewFiles: (reviewId: string, page = 1, limit = 50) =>
    request<{
      items: {
        file_id: string;
        path: string;
        old_path: string | null;
        new_path: string | null;
        status: string;
        is_binary: boolean;
        is_truncated: boolean;
        additions: number;
        deletions: number;
        hunks: number;
        language: string;
      }[];
      total: number;
      page: number;
      limit: number;
      has_next: boolean;
    }>("GET", `/api/v1/reviews/${reviewId}/files${queryString({ page, limit })}`, {
      schema: ReviewFilesSchema,
      retryAuth: true,
    }),
  getReviewFileDetail: (reviewId: string, fileId: string) =>
    request<ReviewFileDetail>("GET", `/api/v1/reviews/${reviewId}/files/${fileId}`, {
      schema: ReviewFileDetailSchema,
      retryAuth: true,
    }),
  getFindings: (
    reviewId: string,
    params: {
      page?: number;
      limit?: number;
      severity?: string;
      category?: string;
      source?: string;
      confidence?: string;
      status?: string;
      path?: string;
      sort?: string;
      order?: string;
    } = {},
  ) =>
    request<{ items: Finding[]; total: number; page: number; limit: number; has_next: boolean; summary: Record<string, number> }>(
      "GET",
      `/api/v1/reviews/${reviewId}/findings${queryString(params)}`,
      { schema: FindingListSchema, retryAuth: true },
    ),
  getFinding: (findingId: string) =>
    request<Finding>("GET", `/api/v1/findings/${findingId}`, {
      schema: FindingSchema,
      retryAuth: true,
    }),
  cancelReview: (reviewId: string) =>
    request<{ review_run_id: string; status: string }>("POST", `/api/v1/reviews/${reviewId}/cancel`),
  decideFinding: (findingId: string, decision: string, reason: string) =>
    request<{ finding_id: string; status: string; run_gate_state: string | null; run_gate_reason: string | null }>(
      "POST",
      `/api/v1/findings/${findingId}/decisions`,
      { body: { decision, reason }, schema: DecisionSchema },
    ),
  previewPublication: (reviewId: string, fingerprints?: string[]) =>
    request<PublicationPreview>("POST", `/api/v1/reviews/${reviewId}/publication-preview`, {
      body: fingerprints ? { fingerprints } : {},
      schema: PublicationPreviewSchema,
    }),
  publishReview: (reviewId: string, previewToken: string) =>
    request<Publication>("POST", `/api/v1/reviews/${reviewId}/publish`, {
      body: { preview_token: previewToken },
      schema: PublicationSchema,
    }),
  getPublications: (reviewId: string) =>
    request<{ items: Publication[] }>("GET", `/api/v1/reviews/${reviewId}/publications`, {
      schema: PublicationListSchema,
      retryAuth: true,
    }),
  getAnalytics: () =>
    request<Analytics>("GET", "/api/v1/analytics/overview", {
      schema: AnalyticsSchema,
      retryAuth: true,
    }),
  getEvaluations: () =>
    request<{ items: Evaluation[] }>("GET", "/api/v1/evaluations", {
      schema: EvaluationListSchema,
      retryAuth: true,
    }),
  getEvaluation: (evaluationId: string) =>
    request<Evaluation>("GET", `/api/v1/evaluations/${evaluationId}`, {
      schema: EvaluationSchema,
      retryAuth: true,
    }),
  runEvaluation: (payload: {
    dataset_version: "v1" | "v2";
    prompt_version: "v1" | "v2";
    provider?: "fake";
    max_cases?: number;
  }) =>
    request<Evaluation>("POST", "/api/v1/evaluations/run", {
      body: payload,
      schema: EvaluationSchema,
    }),
  getPolicy: (repositoryId: string) =>
    request<Policy>("GET", `/api/v1/repositories/${repositoryId}/policy`, {
      schema: PolicySchema,
      retryAuth: true,
    }),
  patchPolicy: (repositoryId: string, patch: Record<string, unknown>) =>
    request<Policy>("PATCH", `/api/v1/repositories/${repositoryId}/policy`, {
      body: patch,
      schema: PolicySchema,
    }),
  patchRepositorySettings: (
    repositoryId: string,
    patch: { enabled?: boolean; auto_review?: boolean; notify_on_complete?: boolean; publish_enabled?: boolean },
  ) =>
    request<Repository>("PATCH", `/api/v1/repositories/${repositoryId}/settings`, {
      body: patch,
      schema: RepositorySchema,
    }),
  syncRepository: (repositoryId: string) =>
    request<{ repository_id: string; pull_requests_seen: number; updated: number; skipped: number; message: string }>(
      "POST",
      `/api/v1/repositories/${repositoryId}/sync`,
    ),
  getIncidents: () =>
    request<{ items: IncidentSummary[] }>("GET", "/api/v1/aiops/incidents", {
      schema: IncidentListSchema,
      retryAuth: true,
    }),
  getIncident: (incidentId: string) =>
    request<IncidentDetail>("GET", `/api/v1/aiops/incidents/${incidentId}`, {
      schema: IncidentDetailSchema,
      retryAuth: true,
    }),
  analyzeIncident: (incidentId: string, body: { window_minutes?: number; use_ai?: boolean } = {}) =>
    request<IncidentDetail>("POST", `/api/v1/aiops/incidents/${incidentId}/analyze`, {
      body: { window_minutes: body.window_minutes ?? 30, use_ai: body.use_ai ?? true },
      schema: IncidentDetailSchema,
    }),
  decideHypothesis: (
    incidentId: string,
    hypothesisId: string,
    body: { decision: "approve" | "dismiss"; reason?: string },
  ) =>
    request<IncidentDetail>(
      "POST",
      `/api/v1/aiops/incidents/${incidentId}/hypotheses/${hypothesisId}/decision`,
      { body, schema: IncidentDetailSchema },
    ),
  getGitHubStatus: () =>
    request<GitHubStatus>("GET", "/api/v1/github/status", {
      schema: GitHubStatusSchema,
      retryAuth: true,
    }),
  syncGitHubApp: () =>
    request<{
      mode: string;
      installations_seen: number;
      installations_added: number;
      installations_updated: number;
      repositories_seen: number;
      repositories_added: number;
      repositories_updated: number;
      skipped_not_allowed: number;
      skipped_cross_workspace: number;
      diagnostics: string[];
    }>("POST", "/api/v1/github/sync"),
  disconnectRepository: (repositoryId: string) =>
    request<Repository>("POST", `/api/v1/repositories/${repositoryId}/disconnect`, {
      schema: RepositorySchema,
    }),
  demoImport: (payload: {
    title: string;
    diff: string;
    repository_id?: string;
    number?: number;
    base_files?: { path: string; content: string }[];
    head_files?: { path: string; content: string }[];
  }) =>
    request<{
      repository_id: string;
      pull_request_id: string;
      review_run_id: string;
      head_sha: string;
      changed_files: number;
      warnings: string[];
    }>("POST", "/api/v1/demo/import", { body: payload, schema: DemoImportResponseSchema }),
};
